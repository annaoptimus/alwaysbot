"""Diagnostic automatique : un bot en panne est signalé, un autre peut le relancer."""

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

from alwaysbot.diagnosis import REASONS
from alwaysbot.studio import OWNER, Studio


def _fault_notices(studio: Studio) -> list[dict]:
    data = json.loads(Path(studio.path).read_text(encoding="utf-8"))
    return [notice for notice in data.get("notices") or [] if notice.get("kind") == "fault"]


def _keep(studio: Studio, *ids: str) -> None:
    """Pause every bot except these, so only they count as healthy peers."""
    keep = set(ids)
    for bot in studio.view()["bots"]:
        if bot["id"] not in keep:
            studio.pause_bot(bot["id"], True)


class DetectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = Studio(Path(self.tmp.name) / "studio.json")
        self.bot = self.studio.add_bot("Perso", "Personnel")

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_or_two_model_errors_are_not_a_failure(self):
        self.studio.note_failure(self.bot["id"], "model", now=1000)
        self.studio.note_failure(self.bot["id"], "model", now=1001)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))
        shown = next(bot for bot in self.studio.view()["bots"] if bot["id"] == self.bot["id"])
        self.assertIsNone(shown["fault"])
        self.assertFalse(shown["can_restart"])

    def test_three_model_errors_are_signaled_once_with_the_reason_and_the_time(self):
        for moment in (1000, 1001, 1002):
            self.studio.note_failure(self.bot["id"], "model", now=moment)
        fault = self.studio.fault_of(self.bot["id"])
        self.assertEqual(fault["kind"], "model")
        self.assertEqual(fault["reason"], REASONS["model"])
        self.assertEqual(fault["since"], 1002)
        self.assertFalse(fault["gave_up"])
        shown = next(bot for bot in self.studio.view()["bots"] if bot["id"] == self.bot["id"])
        self.assertEqual(shown["fault"]["reason"], REASONS["model"])
        self.assertEqual(shown["fault"]["since"], 1002)
        self.assertTrue(shown["can_restart"])
        notices = _fault_notices(self.studio)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["title"], "Perso est en panne")
        self.assertIn("plusieurs fois", notices[0]["text"])
        replies = [reply for reply in self.studio.view()["replies"] if reply["kind"] == "fault"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["bot_id"], self.bot["id"])
        # Still down, still the same incident: no second notice.
        self.studio.note_failure(self.bot["id"], "model", now=1003)
        self.assertEqual(len(_fault_notices(self.studio)), 1)

    def test_a_successful_reply_clears_the_failure_and_the_next_one_is_signaled_again(self):
        for moment in (1000, 1001, 1002):
            self.studio.note_failure(self.bot["id"], "model", now=moment)
        self.studio.note_success(self.bot["id"], now=1010)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))
        for moment in (2000, 2001, 2002):
            self.studio.note_failure(self.bot["id"], "model", now=moment)
        self.assertEqual(len(_fault_notices(self.studio)), 2)
        self.assertEqual(self.studio.fault_of(self.bot["id"])["since"], 2002)

    def test_three_tool_failures_in_a_row_are_a_failure_and_a_success_in_between_is_not(self):
        self.studio.note_success(self.bot["id"], [{"ok": False}, {"ok": True}, {"ok": False}], now=1000)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))
        self.studio.note_failure(self.bot["id"], "tools", now=1001)
        self.studio.note_failure(self.bot["id"], "tools", now=1002)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))
        self.studio.note_tools(self.bot["id"], [{"ok": False}, {"ok": False}, {"ok": False}], now=1003)
        fault = self.studio.fault_of(self.bot["id"])
        self.assertEqual(fault["kind"], "tools")
        self.assertEqual(fault["reason"], REASONS["tools"])

    def test_an_uncaught_exception_is_a_failure_at_once(self):
        self.studio.note_failure(self.bot["id"], "exception", immediate=True, now=1000)
        fault = self.studio.fault_of(self.bot["id"])
        self.assertEqual(fault["kind"], "exception")
        self.assertIn("inattendue", fault["reason"])
        self.assertEqual(fault["since"], 1000)

    def test_a_stuck_generation_is_a_failure_and_a_short_one_is_not(self):
        chat = self.studio.open_chat(self.bot["id"])
        self.studio.enqueue(chat["id"], "bonjour")
        self.assertTrue(self.studio.claim(chat["id"]))
        self.studio.diagnose(now=time.time() + 30, stuck_after=3600, repair=False)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))
        self.studio.diagnose(now=time.time() + 4000, stuck_after=3600, repair=False)
        fault = self.studio.fault_of(self.bot["id"])
        self.assertEqual(fault["kind"], "stuck")
        self.assertIn("trop longtemps", fault["reason"])
        self.assertGreater(fault["since"], 0)
        # The waiting message is still there.
        self.assertEqual(self.studio.chat_view(chat["id"])["messages"][0]["text"], "bonjour")

    def test_an_inconsistent_discussion_is_a_failure(self):
        chat = self.studio.open_chat(self.bot["id"])
        self.studio.enqueue(chat["id"], "bonjour")
        self.assertTrue(self.studio.claim(chat["id"]))
        data = json.loads(Path(self.studio.path).read_text(encoding="utf-8"))
        for item in data["chats"]:
            if item["id"] == chat["id"]:
                for message in item["messages"]:
                    message.pop("pending", None)
                item["queue"] = "busy"
                item["queue_since"] = 1000
        Path(self.studio.path).write_text(json.dumps(data), encoding="utf-8")
        self.studio.diagnose(now=1020, stuck_after=99999, repair=False)
        fault = self.studio.fault_of(self.bot["id"])
        self.assertEqual(fault["kind"], "inconsistent")
        self.assertIn("aucun message", fault["reason"])

    def test_a_paused_or_hidden_bot_is_not_counted_as_down(self):
        # Errors while paused do not become a failure once the bot resumes.
        self.studio.pause_bot(self.bot["id"], True)
        for moment in range(5):
            self.studio.note_failure(self.bot["id"], "model", now=1000 + moment)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))
        self.studio.pause_bot(self.bot["id"], False)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))

        # A real failure is hidden from the list while the bot is paused, and comes back after.
        for moment in (2000, 2001, 2002):
            self.studio.note_failure(self.bot["id"], "model", now=moment)
        self.assertTrue(self.studio.fault_of(self.bot["id"])["down"])
        self.studio.pause_bot(self.bot["id"], True)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))
        shown = next(bot for bot in self.studio.view()["bots"] if bot["id"] == self.bot["id"])
        self.assertIsNone(shown["fault"])
        self.assertTrue(shown["paused"])
        self.studio.pause_bot(self.bot["id"], False)
        self.assertEqual(self.studio.fault_of(self.bot["id"])["kind"], "model")

        # Hidden is not a failure either, and errors while hidden are not kept.
        self.studio.note_success(self.bot["id"], now=3000)
        self.studio.hide_bot(self.bot["id"], True)
        for moment in range(5):
            self.studio.note_failure(self.bot["id"], "model", now=4000 + moment)
        self.studio.hide_bot(self.bot["id"], False)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))

    def test_a_paused_bot_left_busy_is_not_stuck(self):
        chat = self.studio.open_chat(self.bot["id"])
        self.studio.enqueue(chat["id"], "bonjour")
        self.assertTrue(self.studio.claim(chat["id"]))
        self.studio.pause_bot(self.bot["id"], True)
        self.studio.diagnose(now=time.time() + 99999, stuck_after=10, repair=False)
        self.assertIsNone(self.studio.fault_of(self.bot["id"]))


class RestartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = Studio(Path(self.tmp.name) / "studio.json")
        self.broken = self.studio.add_bot("Trading", "Marchés")
        self.healer = self.studio.add_bot("Perso", "Personnel")
        _keep(self.studio, self.broken["id"], self.healer["id"])

    def tearDown(self):
        self.tmp.cleanup()

    def _break(self, now: float) -> None:
        for step in range(3):
            self.studio.note_failure(self.broken["id"], "model", now=now + step)

    def test_another_healthy_bot_restarts_it_and_keeps_its_work(self):
        self.studio.set_instructions(self.broken["id"], "Sois bref.")
        self.studio.remember(self.broken["id"], "Le chat s'appelle Mina")
        chat = self.studio.open_chat(self.broken["id"])
        self.studio.enqueue(chat["id"], "un")
        self.studio.enqueue(chat["id"], "deux")
        self.studio.fail_batch(chat["id"], "modèle en panne")
        self._break(1000)
        self.assertEqual(self.studio.fault_of(self.broken["id"])["kind"], "model")
        # The messages are still the discussion: nothing was deleted to "fix" the bot.
        self.assertEqual(
            [message["text"] for message in self.studio.chat_view(chat["id"])["messages"]],
            ["un", "deux"],
        )
        self.studio.diagnose(now=1100)
        self.assertIsNone(self.studio.fault_of(self.broken["id"]))
        repair = self.studio.bot_health(self.broken["id"])["repairs"][-1]
        self.assertEqual(repair["by"], "Perso")
        self.assertNotEqual(repair["by"], "Trading")
        self.assertTrue(repair["ok"])
        self.assertIn("Relance automatique par Perso", repair["note"])
        self.assertIn("marché", repair["note"])
        shown = next(bot for bot in self.studio.view()["bots"] if bot["id"] == self.broken["id"])
        self.assertEqual(shown["instructions"], "Sois bref.")
        self.assertIn("Le chat s'appelle Mina", shown["memory"])
        self.assertEqual(
            [message["text"] for message in self.studio.chat_view(chat["id"])["messages"]],
            ["un", "deux"],
        )
        self.assertEqual(self.studio.chat_view(chat["id"])["queue"]["state"], "")

    def test_automatic_restarts_stop_after_three_and_the_signal_says_so(self):
        for cycle in range(3):
            self._break(1000 + cycle * 10)
            self.assertTrue(self.studio.fault_of(self.broken["id"])["down"])
            self.studio.diagnose(now=1000 + cycle * 10)
            self.assertIsNone(self.studio.fault_of(self.broken["id"]))
            self.assertEqual(self.studio.bot_health(self.broken["id"])["attempts"], cycle + 1)
        self._break(2000)
        fault = self.studio.fault_of(self.broken["id"])
        self.assertTrue(fault["gave_up"])
        self.assertEqual(fault["attempts"], 3)
        self.assertIn("n'ont pas suffi", fault["reason"])
        self.assertIn(REASONS["model"], fault["reason"])
        repairs_before = len(self.studio.bot_health(self.broken["id"])["repairs"])
        self.studio.diagnose(now=2100)
        self.studio.diagnose(now=2200)
        again = self.studio.fault_of(self.broken["id"])
        self.assertTrue(again["down"])
        self.assertEqual(again["attempts"], 3)
        self.assertEqual(len(self.studio.bot_health(self.broken["id"])["repairs"]), repairs_before)
        self.assertEqual(len(_fault_notices(self.studio)), 1)

    def test_a_person_restarts_through_another_bot_and_a_collaborator_cannot(self):
        project = self.studio.add_project("Cabinet")
        self.studio.invite(project["id"], OWNER, "Lea")
        self.studio.invite(project["id"], OWNER, "Marc")
        self.studio.set_member_role(project["id"], OWNER, "marc", "manager")
        self._break(1000)
        with self.assertRaises(PermissionError):
            self.studio.restart(self.broken["id"], "lea")
        self.assertTrue(self.studio.fault_of(self.broken["id"])["down"])
        lea = next(bot for bot in self.studio.view("lea")["bots"] if bot["id"] == self.broken["id"])
        marc = next(bot for bot in self.studio.view("marc")["bots"] if bot["id"] == self.broken["id"])
        self.assertFalse(lea["can_restart"])
        self.assertTrue(marc["can_restart"])
        refused = self.studio.restart(self.healer["id"], "marc", now=1500)
        self.assertFalse(refused["ok"])
        self.assertIn("pas en panne", refused["error"])
        result = self.studio.restart(self.broken["id"], "marc", now=1600)
        self.assertTrue(result["ok"])
        self.assertEqual(result["by"], "Perso")
        self.assertIn("Marc", result["note"])
        self.assertIn("marché", result["note"])
        self.assertIsNone(self.studio.fault_of(self.broken["id"]))
        self.assertIsNone(result["fault"])

    def test_without_a_healthy_bot_the_service_restarts_and_a_pause_is_refused(self):
        self.studio.pause_bot(self.healer["id"], True)
        self._break(1000)
        self.studio.diagnose(now=1100)
        fault = self.studio.fault_of(self.broken["id"])
        self.assertTrue(fault["down"])
        self.assertEqual(fault["attempts"], 0)
        self.studio.pause_bot(self.broken["id"], True)
        paused = self.studio.restart(self.broken["id"], OWNER, now=1200)
        self.assertFalse(paused["ok"])
        self.assertIn("pause", paused["error"])
        self.studio.pause_bot(self.broken["id"], False)
        result = self.studio.restart(self.broken["id"], OWNER, now=1300)
        self.assertTrue(result["ok"])
        self.assertEqual(result["by"], "le service")
        self.assertIn("propriétaire", result["note"])
        self.assertIsNone(self.studio.fault_of(self.broken["id"]))


class DiagnosisHttpTests(unittest.TestCase):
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

        def fail(base_url, api_key, model, messages, tools=None):
            from alwaysbot.provider import ProviderError
            raise ProviderError("modèle en panne")

        bot._post = fail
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

    def test_three_model_errors_are_shown_and_restart_keeps_the_discussion(self):
        bots = self.call("/v1/studio")["bots"]
        target = bots[0]
        for other in bots[1:]:
            self.call("/v1/bots/pause", {"id": other["id"], "paused": True})
        self.call("/v1/bots/instructions", {"id": target["id"], "instructions": "Réponds en une phrase."})
        chat_id = self.call("/v1/chats", {"bot_id": target["id"]})["chat"]["id"]
        for text in ("un", "deux", "trois"):
            self.call("/v1/chat", {"message": text, "chat_id": chat_id, "thread": chat_id})
            self.assertTrue(self.wait_for(lambda: self.call("/v1/chats?id=" + chat_id)["chat"]["queue"]["state"] == "error"))
        shown = next(bot for bot in self.call("/v1/studio")["bots"] if bot["id"] == target["id"])
        self.assertEqual(shown["fault"]["kind"], "model")
        self.assertIn("plusieurs fois", shown["fault"]["reason"])
        self.assertGreater(shown["fault"]["since"], 0)
        self.assertTrue(shown["can_restart"])
        replies = [reply for reply in self.call("/v1/studio")["replies"] if reply.get("kind") == "fault"]
        self.assertEqual(len(replies), 1)
        # A collaborator cannot. A manager can, and the discussion stays.
        project = self.call("/v1/projects", {"name": "Cabinet"})["project"]
        self.call("/v1/projects/invite", {"project": project["id"], "who": "huuchihoang@gmail.com"})
        refused = self.call("/v1/bots/restart", {"id": target["id"]}, who="guest")
        self.assertEqual(refused["_status"], 403)
        self.assertTrue(next(bot for bot in self.call("/v1/studio")["bots"] if bot["id"] == target["id"])["fault"])
        self.call("/v1/projects/members/role", {"project": project["id"], "member": "huuchihoang@gmail.com", "role": "manager"})
        healed = next(bot for bot in self.call("/v1/studio", who="guest")["bots"] if bot["id"] == target["id"])
        self.assertTrue(healed["can_restart"])
        result = self.call("/v1/bots/restart", {"id": target["id"]}, who="guest")
        self.assertTrue(result["ok"])
        self.assertEqual(result["by"], "le service")
        self.assertIn("marché", result["note"])
        after = next(bot for bot in self.call("/v1/studio")["bots"] if bot["id"] == target["id"])
        self.assertIsNone(after["fault"])
        self.assertEqual(after["instructions"], "Réponds en une phrase.")
        chat = self.call("/v1/chats?id=" + chat_id)["chat"]
        self.assertEqual([message["text"] for message in chat["messages"]], ["un", "deux", "trois"])


if __name__ == "__main__":
    unittest.main()

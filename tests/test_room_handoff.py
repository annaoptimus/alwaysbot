"""In the shared room, an agent's reply that mentions another agent makes it answer in the same thread."""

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

from alwaysbot.studio import OWNER
from test_room import _answer_all, _setup


class HandoffStudioTests(unittest.TestCase):
    def test_agent_reply_mentioning_another_agent_calls_it_in_the_same_thread(self):
        tmp, studio, project, manager, trading = _setup()
        with tmp:
            _room, pending = studio.room_post(project["id"], "luan", "@Manager Chismile prépare le bilan")
            root = pending[0]
            job = studio.room_claim(project["id"], root)
            self.assertNotIn("from", job)
            studio.room_answer(project["id"], root, job, "Je demande les chiffres. @Trading donne le cours")
            room = studio.room_view(project["id"], "luan")
            self.assertEqual([w["name"] for w in room["messages"][0]["waiting"]], ["Trading"])
            job = studio.room_claim(project["id"], root)
            self.assertEqual(job["bot_id"], trading["id"])
            self.assertEqual(job["from"], manager["id"])
            self.assertEqual(job["depth"], 1)
            brief, _history, question = studio.room_context(project["id"], root, job)
            self.assertIn("mentionne-le avec @", brief)
            self.assertIn("donne le cours", question)
            self.assertIn("Manager Chismile (agent)", question)
            studio.room_answer(project["id"], root, job, "Le cours est stable", "DeepSeek")
            thread = studio.room_view(project["id"], "luan")["messages"][0]["thread"]
            self.assertEqual([t["name"] for t in thread], ["Manager Chismile", "Trading"])
            self.assertNotIn("handoff_from", thread[0])
            self.assertEqual(thread[1]["handoff_from"], "Manager Chismile")
            self.assertEqual(studio.room_view(project["id"], "luan")["messages"][0]["waiting"], [])
            other = studio.room_view(project["id"], OWNER)["messages"][0]["thread"]
            self.assertEqual([t["text"] for t in other], [t["text"] for t in thread])

    def test_self_mention_and_error_do_not_call_anyone(self):
        tmp, studio, project, manager, _trading = _setup()
        with tmp:
            _room, pending = studio.room_post(project["id"], "luan", "@Manager Chismile ?")
            root = pending[0]
            job = studio.room_claim(project["id"], root)
            studio.room_answer(project["id"], root, job, "Moi, @Manager Chismile, je réponds.")
            self.assertEqual(studio.room_view(project["id"], "luan")["messages"][0]["waiting"], [])
            _room, pending = studio.room_post(project["id"], "luan", "@Manager Chismile encore ?")
            root = pending[0]
            job = studio.room_claim(project["id"], root)
            studio.room_answer(project["id"], root, job, "Pas de réponse : @Trading", error=True)
            self.assertEqual(studio.room_view(project["id"], "luan")["messages"][1]["waiting"], [])

    def test_two_agents_calling_each_other_stop_after_the_limit(self):
        tmp, studio, project, manager, _trading = _setup()
        with tmp:
            _room, pending = studio.room_post(project["id"], "luan", "@Manager Chismile commence")
            root = pending[0]
            turns = 0
            while True:
                job = studio.room_claim(project["id"], root)
                if job is None:
                    break
                turns += 1
                self.assertLess(turns, 20)
                other = "@Trading" if job["bot_id"] == manager["id"] else "@Manager Chismile"
                studio.room_answer(project["id"], root, job, "À toi " + other)
            thread = studio.room_view(project["id"], "luan")["messages"][0]["thread"]
            agents = [t for t in thread if t["kind"] == "agent"]
            self.assertEqual(len(agents), 7)  # the first answer, then 6 handoffs
            self.assertEqual(thread[-1]["kind"], "note")
            self.assertIn("Relais entre agents arrêté", thread[-1]["text"])
            self.assertEqual(studio.room_view(project["id"], "luan")["messages"][0]["waiting"], [])

    def test_reply_can_call_two_agents(self):
        tmp, studio, project, _manager, _trading = _setup()
        with tmp:
            _room, pending = studio.room_post(project["id"], "luan", "@Manager Chismile ?")
            root = pending[0]
            job = studio.room_claim(project["id"], root)
            studio.room_answer(project["id"], root, job, "@Trading et @Perso, votre avis ?")
            names = [w["name"] for w in studio.room_view(project["id"], "luan")["messages"][0]["waiting"]]
            self.assertEqual(names, ["Trading", "Perso"])
            _answer_all(studio, project["id"], [root])
            thread = studio.room_view(project["id"], "luan")["messages"][0]["thread"]
            self.assertEqual(sorted(t["name"] for t in thread[1:]), ["Perso", "Trading"])
            self.assertTrue(all(t["handoff_from"] == "Manager Chismile" for t in thread[1:]))

    def test_handoff_to_a_paused_agent_waits_for_the_resume(self):
        tmp, studio, project, _manager, trading = _setup()
        with tmp:
            studio.pause_bot(trading["id"], True)
            _room, pending = studio.room_post(project["id"], "luan", "@Manager Chismile ?")
            root = pending[0]
            job = studio.room_claim(project["id"], root)
            studio.room_answer(project["id"], root, job, "@Trading ton avis ?")
            self.assertIsNone(studio.room_claim(project["id"], root))
            waiting = studio.room_view(project["id"], "luan")["messages"][0]["waiting"]
            self.assertEqual([(w["name"], w.get("paused")) for w in waiting], [("Trading", True)])
            studio.pause_bot(trading["id"], False)
            self.assertIn((project["id"], root), studio.room_waiting_for(trading["id"]))
            job = studio.room_claim(project["id"], root)
            self.assertEqual(job["bot_id"], trading["id"])


class HandoffHttpTests(unittest.TestCase):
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

        def fake(base_url, api_key, model, messages, tools=None):
            system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
            who = system.split("Tu es ", 1)[1].split(",")[0] if "Tu es " in system else "?"
            if who == "Manager Chismile":
                return {"role": "assistant", "content": "Je passe la main. @trading, donne le cours."}
            return {"role": "assistant", "content": "Réponse de " + who}

        bot._post = fake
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
        self.call("owner", "/v1/me")
        self.call("guest", "/v1/me", headers={"Tailscale-User-Login": "huuchihoang@gmail.com"})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, who, path, body=None, headers=None):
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

    def test_agent_handoff_over_http_is_seen_by_every_member(self):
        pid = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]["id"]
        self.call("owner", "/v1/projects/invite", {"project": pid, "who": "huuchihoang@gmail.com"})
        self.call("guest", "/v1/rooms", {"project": pid, "text": "@Manager Chismile résume"})
        room = None
        for _ in range(100):
            room = self.call("owner", "/v1/rooms?project=" + pid)["room"]
            thread = room["messages"][0]["thread"] if room["messages"] else []
            if len(thread) >= 2 and not room["messages"][0]["waiting"]:
                break
            time.sleep(0.1)
        thread = room["messages"][0]["thread"]
        self.assertEqual([t["name"] for t in thread], ["Manager Chismile", "Trading"])
        self.assertEqual(thread[1]["handoff_from"], "Manager Chismile")
        self.assertEqual(thread[1]["text"], "Réponse de Trading")
        theirs = self.call("guest", "/v1/rooms?project=" + pid)["room"]["messages"][0]["thread"]
        self.assertEqual([(t["name"], t["text"]) for t in theirs], [(t["name"], t["text"]) for t in thread])
        page = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8")
        self.assertIn("appelé par", page)
        self.assertIn("room-note", page)


if __name__ == "__main__":
    unittest.main()

"""Shared project room like Buzz: mention an agent, it replies in the thread, everyone sees the work."""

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


def _setup():
    tmp = tempfile.TemporaryDirectory()
    studio = Studio(Path(tmp.name) / "studio.json")
    project = studio.add_project("Cabinet")
    manager = next(b for b in studio.view()["bots"] if b["name"] == "Manager Chismile")
    trading = next(b for b in studio.view()["bots"] if b["name"] == "Trading")
    studio.invite(project["id"], OWNER, "luan")
    return tmp, studio, project, manager, trading


def _answer_all(studio, project_id, roots, text="réponse"):
    for root in roots:
        while True:
            job = studio.room_claim(project_id, root)
            if job is None:
                break
            studio.room_answer(project_id, root, job, text + " de " + job["bot_id"])


class RoomStudioTests(unittest.TestCase):
    def test_room_is_created_and_listed_for_the_project(self):
        tmp, studio, project, _m, _t = _setup()
        with tmp:
            room = studio.room_view(project["id"], OWNER)
            self.assertEqual(room["project"]["id"], project["id"])
            self.assertEqual(room["messages"], [])
            names = [a["name"] for a in room["agents"]]
            self.assertIn("Manager Chismile", names)
            self.assertIn("Trading", names)
            saved = json.loads((Path(tmp.name) / "studio.json").read_text(encoding="utf-8"))
            self.assertIn(project["id"], saved["rooms"])

    def test_mentions_match_names_with_spaces_case_and_accents(self):
        tmp, studio, project, manager, trading = _setup()
        with tmp:
            bots = studio.room_agents()
            self.assertEqual(studio.find_mentions("@Manager Chismile peux-tu ?", bots), [manager["id"]])
            self.assertEqual(studio.find_mentions("salut @manager chismile et @TRADING", bots), [manager["id"], trading["id"]])
            self.assertEqual(studio.find_mentions("@Trading @Trading", bots), [trading["id"]])
            self.assertEqual(studio.find_mentions("écris à trading@example.com", bots), [])
            self.assertEqual(studio.find_mentions("@TradingX", bots), [])
            self.assertEqual(studio.find_mentions("pas de mention", bots), [])

    def test_post_and_mention_reply_in_thread(self):
        tmp, studio, project, manager, trading = _setup()
        with tmp:
            room, pending = studio.room_post(project["id"], OWNER, "Bonjour à tous")
            self.assertEqual(pending, [])
            self.assertEqual(len(room["messages"]), 1)
            room, pending = studio.room_post(project["id"], "luan", "@Manager Chismile résume le projet")
            self.assertEqual(len(pending), 1)
            root = pending[0]
            self.assertEqual(room["messages"][1]["waiting"][0]["bot_id"], manager["id"])
            job = studio.room_claim(project["id"], root)
            self.assertEqual(job["bot_id"], manager["id"])
            self.assertIsNone(studio.room_claim(project["id"], root))
            brief, history, question = studio.room_context(project["id"], root, job)
            self.assertIn("pièce commune", brief)
            self.assertIn("Manager Chismile", brief)
            self.assertIn("résume le projet", question)
            self.assertIn("Bonjour à tous", history[0]["text"])
            studio.room_answer(project["id"], root, job, "Voici le résumé", "MiniMax")
            room = studio.room_view(project["id"], OWNER)
            thread = room["messages"][1]["thread"]
            self.assertEqual(len(thread), 1)
            self.assertEqual(thread[0]["kind"], "agent")
            self.assertEqual(thread[0]["name"], "Manager Chismile")
            self.assertEqual(thread[0]["model"], "MiniMax")
            self.assertEqual(room["messages"][1]["waiting"], [])
            self.assertEqual(room["messages"][0]["thread"], [])

    def test_members_see_the_same_room_and_threads(self):
        tmp, studio, project, manager, _t = _setup()
        with tmp:
            _room, pending = studio.room_post(project["id"], OWNER, "@Trading donne le cours")
            _answer_all(studio, project["id"], pending)
            studio.room_post(project["id"], "luan", "merci", parent=pending[0])
            mine = studio.room_view(project["id"], OWNER)["messages"]
            theirs = studio.room_view(project["id"], "luan")["messages"]
            strip = lambda msgs: [(m["text"], m["author"], [r["text"] for r in m["thread"]]) for m in msgs]
            self.assertEqual(strip(mine), strip(theirs))
            self.assertEqual(mine[0]["name"], "Toi")
            self.assertEqual(theirs[0]["name"], "Propriétaire")
            self.assertEqual([r["name"] for r in theirs[0]["thread"]], ["Trading", "Toi"])
            self.assertEqual([r["name"] for r in mine[0]["thread"]], ["Trading", "luan"])

    def test_non_member_and_rejected_member_are_refused(self):
        tmp, studio, project, _m, _t = _setup()
        with tmp:
            with self.assertRaises(PermissionError):
                studio.room_view(project["id"], "intrus")
            with self.assertRaises(PermissionError):
                studio.room_post(project["id"], "intrus", "coucou")
            studio.room_post(project["id"], "luan", "je suis là")
            studio.remove_member(project["id"], OWNER, "luan")
            with self.assertRaises(PermissionError):
                studio.room_view(project["id"], "luan")
            with self.assertRaises(PermissionError):
                studio.room_post(project["id"], "luan", "encore là ?")
            with self.assertRaises(LookupError):
                studio.room_view("p999", OWNER)

    def test_private_conversations_stay_out_of_the_room(self):
        tmp, studio, project, manager, _t = _setup()
        with tmp:
            private = studio.open_chat(manager["id"], project["id"], "luan")
            studio.add_message(private["id"], "user", "secret privé de luan")
            studio.room_post(project["id"], OWNER, "message commun")
            _room, pending = studio.room_post(project["id"], OWNER, "@Manager Chismile ?")
            job = studio.room_claim(project["id"], pending[0])
            brief, history, question = studio.room_context(project["id"], pending[0], job)
            blob = json.dumps(studio.room_view(project["id"], OWNER), ensure_ascii=False) + brief + json.dumps(history) + question
            self.assertNotIn("secret privé", blob)
            self.assertIn("message commun", json.dumps(studio.room_view(project["id"], "luan"), ensure_ascii=False))

    def test_thread_reply_can_mention_an_agent(self):
        tmp, studio, project, manager, trading = _setup()
        with tmp:
            _room, pending = studio.room_post(project["id"], OWNER, "Sujet ouvert")
            self.assertEqual(pending, [])
            root = studio.room_view(project["id"], OWNER)["messages"][0]["id"]
            _room, pending = studio.room_post(project["id"], "luan", "@Trading ton avis ?", parent=root)
            self.assertEqual(pending, [root])
            _answer_all(studio, project["id"], pending)
            thread = studio.room_view(project["id"], OWNER)["messages"][0]["thread"]
            self.assertEqual([t["kind"] for t in thread], ["human", "agent"])
            with self.assertRaises(LookupError):
                studio.room_post(project["id"], OWNER, "x", parent="r999")
            with self.assertRaises(ValueError):
                studio.room_post(project["id"], OWNER, "   ")


class RoomHttpTests(unittest.TestCase):
    post = None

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
        self.seen = []

        def fake(base_url, api_key, model, messages, tools=None):
            self.seen.append(messages)
            if self.post == "fail":
                from alwaysbot.provider import ProviderError
                raise ProviderError("modèle indisponible")
            system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
            who = system.split("Tu es ", 1)[1].split(",")[0] if "Tu es " in system else "?"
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

    def wait_room(self, who, pid, done):
        for _ in range(100):
            room = self.call(who, "/v1/rooms?project=" + pid)["room"]
            if done(room):
                return room
            time.sleep(0.1)
        return room

    def test_room_over_http(self):
        pid = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]["id"]
        bots = self.call("owner", "/v1/studio")["bots"]
        manager = next(b for b in bots if b["name"] == "Manager Chismile")
        # non-member refused
        self.assertEqual(self.call("guest", "/v1/rooms?project=" + pid)["_status"], 403)
        self.assertEqual(self.call("guest", "/v1/rooms", {"project": pid, "text": "x"})["_status"], 403)
        self.call("owner", "/v1/projects/invite", {"project": pid, "who": "huuchihoang@gmail.com"})
        room = self.call("guest", "/v1/rooms?project=" + pid)
        self.assertEqual(room["_status"], 200)
        self.assertEqual(room["room"]["messages"], [])
        # private conversation of the guest
        private = self.call("guest", "/v1/chats", {"bot_id": manager["id"], "project_id": pid})["chat"]["id"]
        self.call("guest", "/v1/chat", {"message": "secret privé du membre", "chat_id": private})
        # unmentioned message: posted, no agent reply
        posted = self.call("owner", "/v1/rooms", {"project": pid, "text": "Bonjour tout le monde"})
        self.assertEqual(posted["_status"], 200)
        time.sleep(0.5)
        room = self.call("guest", "/v1/rooms?project=" + pid)["room"]
        self.assertEqual([m["text"] for m in room["messages"]], ["Bonjour tout le monde"])
        self.assertEqual(room["messages"][0]["thread"], [])
        # mention: the agent replies in the thread
        self.call("guest", "/v1/rooms", {"project": pid, "text": "@Manager Chismile résume"})
        room = self.wait_room("owner", pid, lambda r: r["messages"][1]["thread"] and not r["messages"][1]["waiting"])
        thread = room["messages"][1]["thread"]
        self.assertEqual(len(thread), 1)
        self.assertEqual(thread[0]["kind"], "agent")
        self.assertEqual(thread[0]["name"], "Manager Chismile")
        self.assertEqual(thread[0]["text"], "Réponse de Manager Chismile")
        self.assertEqual(thread[0].get("model"), "fake")
        self.assertEqual(room["messages"][0]["thread"], [])
        # the other member sees the same
        theirs = self.call("guest", "/v1/rooms?project=" + pid)["room"]["messages"]
        self.assertEqual([(m["text"], [t["text"] for t in m["thread"]]) for m in theirs],
                         [(m["text"], [t["text"] for t in m["thread"]]) for m in room["messages"]])
        # a reply in the thread by the other human is shared too
        root = room["messages"][1]["id"]
        self.assertEqual(self.call("owner", "/v1/rooms", {"project": pid, "text": "merci", "parent": root})["_status"], 200)
        theirs = self.call("guest", "/v1/rooms?project=" + pid)["room"]["messages"]
        self.assertEqual([t["text"] for t in theirs[1]["thread"]], ["Réponse de Manager Chismile", "merci"])
        room_calls = [m for m in self.seen if "pièce commune" in json.dumps(m, ensure_ascii=False)]
        self.assertTrue(room_calls)
        blob = json.dumps(theirs, ensure_ascii=False) + json.dumps(room_calls, ensure_ascii=False)
        self.assertNotIn("secret privé", blob)
        self.assertEqual(self.call("owner", "/v1/rooms", {"project": pid, "text": " "})["_status"], 400)
        # rejected member loses the room
        self.call("owner", "/v1/projects/members/remove", {"project": pid, "member": "huuchihoang@gmail.com"})
        self.assertEqual(self.call("guest", "/v1/rooms?project=" + pid)["_status"], 403)
        self.assertEqual(self.call("guest", "/v1/rooms", {"project": pid, "text": "encore"})["_status"], 403)


class RoomNoKeyTests(RoomHttpTests):
    def setUp(self):
        super().setUp()

    def test_model_failure_is_shown_in_the_thread(self):
        RoomHttpTests.post = "fail"
        try:
            pid = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]["id"]
            self.call("owner", "/v1/rooms", {"project": pid, "text": "@Trading ton avis"})
            room = self.wait_room("owner", pid, lambda r: r["messages"][0]["thread"])
            reply = room["messages"][0]["thread"][0]
            self.assertTrue(reply.get("error"))
            self.assertIn("modèle indisponible", reply["text"])
            self.assertEqual(room["messages"][0]["waiting"], [])
        finally:
            RoomHttpTests.post = None

    def test_room_over_http(self):
        self.skipTest("covered once")


if __name__ == "__main__":
    unittest.main()

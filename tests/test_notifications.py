"""Notification when a reply arrives and the page is not being looked at: server side."""

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.studio import OWNER, Studio


def _studio():
    tmp = tempfile.TemporaryDirectory()
    return tmp, Studio(Path(tmp.name) / "studio.json")


class NotificationStudioTests(unittest.TestCase):
    def test_chat_reply_is_listed_with_its_own_id(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            chat = studio.open_chat(bot["id"])
            studio.add_message(chat["id"], "user", "Salut")
            studio.add_message(chat["id"], "assistant", "Bonjour !")
            studio.add_message(chat["id"], "user", "Encore")
            studio.add_message(chat["id"], "assistant", "Re-bonjour")
            view = studio.view()
            replies = view["replies"]
            self.assertEqual(len(replies), 2)
            self.assertEqual(len({r["id"] for r in replies}), 2)
            self.assertEqual(replies[-1]["kind"], "chat")
            self.assertEqual(replies[-1]["chat_id"], chat["id"])
            self.assertEqual(replies[-1]["text"], "Re-bonjour")
            self.assertFalse(replies[-1]["read"])
            self.assertEqual(view["badge"], 1)
            studio.mark_read(chat["id"])
            view = studio.view()
            self.assertTrue(all(r["read"] for r in view["replies"]))
            self.assertEqual(view["badge"], 0)

    def test_queued_reply_is_listed(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            chat = studio.open_chat(bot["id"])
            studio.enqueue(chat["id"], "Un")
            studio.enqueue(chat["id"], "Deux")
            self.assertTrue(studio.claim(chat["id"]))
            self.assertTrue(studio.finish_batch(chat["id"], 2, "Réponse commune"))
            replies = studio.view()["replies"]
            self.assertEqual([r["text"] for r in replies], ["Réponse commune"])

    def test_muted_chat_gives_no_badge_and_is_flagged(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            chat = studio.open_chat(bot["id"])
            studio.set_muted(chat["id"], True)
            studio.add_message(chat["id"], "user", "Salut")
            studio.add_message(chat["id"], "assistant", "Bonjour")
            view = studio.view()
            self.assertTrue(view["replies"][0]["muted"])
            self.assertTrue(view["chats"][0]["muted"])
            self.assertEqual(view["badge"], 0)

    def test_room_agent_reply_is_unread_per_person_until_seen(self):
        tmp, studio = _studio()
        with tmp:
            project = studio.add_project("Cabinet")
            studio.invite(project["id"], OWNER, "luan")
            _room, roots = studio.room_post(project["id"], OWNER, "@Perso une idée ?")
            job = studio.room_claim(project["id"], roots[0])
            studio.room_answer(project["id"], roots[0], job, "Voici une idée")
            for who in (OWNER, "luan"):
                view = studio.view(who)
                rooms = [r for r in view["replies"] if r["kind"] == "room"]
                self.assertEqual(len(rooms), 1, who)
                self.assertFalse(rooms[0]["read"], who)
                self.assertEqual(view["room_unread"], {project["id"]: 1}, who)
                self.assertEqual(view["badge"], 1, who)
            # Room replies are not mixed into the old notices list.
            self.assertEqual(studio.view()["notices"], [])
            studio.mark_room_read(project["id"], "luan")
            self.assertEqual(studio.view("luan")["badge"], 0)
            self.assertEqual(studio.view(OWNER)["badge"], 1)
            studio.mark_room_read(project["id"], OWNER)
            self.assertEqual(studio.view(OWNER)["room_unread"], {})

    def test_room_error_is_not_a_reply(self):
        tmp, studio = _studio()
        with tmp:
            project = studio.add_project("Cabinet")
            _room, roots = studio.room_post(project["id"], OWNER, "@Perso ?")
            job = studio.room_claim(project["id"], roots[0])
            studio.room_answer(project["id"], roots[0], job, "Pas de réponse", error=True)
            self.assertEqual(studio.view()["replies"], [])

    def test_private_reply_of_someone_else_is_not_listed(self):
        tmp, studio = _studio()
        with tmp:
            project = studio.add_project("Cabinet")
            studio.invite(project["id"], OWNER, "luan")
            bot = studio.view()["bots"][0]
            chat = studio.open_chat(bot["id"], project["id"], "luan")
            studio.add_message(chat["id"], "user", "Secret")
            studio.add_message(chat["id"], "assistant", "Réponse privée")
            self.assertEqual(studio.view(OWNER)["replies"], [])
            self.assertEqual(len(studio.view("luan")["replies"]), 1)

    def test_old_notice_ids_are_not_reused(self):
        tmp = tempfile.TemporaryDirectory()
        with tmp:
            path = Path(tmp.name) / "studio.json"
            studio = Studio(path)
            bot = studio.view()["bots"][0]
            chat = studio.open_chat(bot["id"])
            data = json.loads(path.read_text(encoding="utf-8"))
            data.pop("notice_seq", None)
            data["notices"] = [{"id": "n40", "title": "x", "text": "y", "chat_id": chat["id"], "unread": False}]
            path.write_text(json.dumps(data), encoding="utf-8")
            studio = Studio(path)
            studio.add_message(chat["id"], "assistant", "Nouveau")
            ids = [r["id"] for r in studio.view()["replies"]]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertNotEqual(ids[-1], "n40")


class NotificationHttpTests(unittest.TestCase):
    def test_service_worker_and_room_read_route(self):
        import argparse
        from alwaysbot import __main__ as main

        tmp = tempfile.TemporaryDirectory()
        with tmp:
            home = Path(tmp.name)
            config = home / "bot.json"
            config.write_text(json.dumps({"name": "anna"}), encoding="utf-8")
            bot = main._bot(argparse.Namespace(config=str(config), home=str(home)))
            server = ThreadingHTTPServer(("127.0.0.1", 0), None)
            port = server.server_address[1]
            server.server_close()
            thread = threading.Thread(target=main._serve, args=(bot, "127.0.0.1", port), daemon=True)
            thread.start()
            import time
            base = f"http://127.0.0.1:{port}"
            for _ in range(50):
                try:
                    urllib.request.urlopen(base + "/health", timeout=1)
                    break
                except Exception:
                    time.sleep(0.1)
            with urllib.request.urlopen(base + "/sw.js") as res:
                body = res.read().decode("utf-8")
                self.assertIn("javascript", res.headers.get("Content-Type"))
            self.assertIn("notificationclick", body)
            self.assertIn("alwaysbot-open", body)


if __name__ == "__main__":
    unittest.main()

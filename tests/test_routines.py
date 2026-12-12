"""Routines : heure, jour, et déclencheur. Historique de chaque passage."""

import argparse
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from alwaysbot.routines import Routines, next_run, schedule_label, slots_between

BRUSSELS = ZoneInfo("Europe/Brussels")


def brussels(year, month, day, hour, minute, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=BRUSSELS).timestamp()


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "routines.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_weekly_slots_follow_brussels_time_and_days(self):
        store = Routines(self.path)
        # Monday 7 Dec 2026, 10:00 Brussels.
        created = brussels(2026, 12, 7, 10, 0)
        routine = store.create("b1", {"name": "Matin", "instruction": "Résume", "schedule": {"type": "weekly", "time": "08:30", "days": [0, 2, 4]}}, now=created)
        self.assertEqual(routine["schedule_label"], "lun., mer., ven. à 08:30")
        # Next slot: Wednesday 9 Dec 08:30 Brussels = 07:30 UTC.
        self.assertEqual(routine["next_run"], brussels(2026, 12, 9, 8, 30))
        self.assertEqual(datetime.fromtimestamp(routine["next_run"], timezone.utc).hour, 7)
        self.assertEqual(store.due(brussels(2026, 12, 9, 8, 29)), [])
        due = store.due(brussels(2026, 12, 9, 8, 30, 5))
        self.assertEqual(due, [(routine["id"], brussels(2026, 12, 9, 8, 30))])
        # The same slot never runs twice.
        self.assertEqual(store.due(brussels(2026, 12, 9, 8, 31)), [])
        self.assertEqual(store.due(brussels(2026, 12, 9, 12, 0)), [])
        # Thursday is not chosen, Friday is.
        self.assertEqual(store.due(brussels(2026, 12, 10, 9, 0)), [])
        self.assertEqual(len(store.due(brussels(2026, 12, 11, 8, 30))), 1)

    def test_summer_time_and_labels(self):
        routine = {"enabled": True, "schedule": {"type": "weekly", "time": "08:00", "days": [0, 1, 2, 3, 4, 5, 6]}}
        # July: Brussels is UTC+2.
        nxt = next_run(routine, brussels(2027, 7, 1, 7, 0))
        self.assertEqual(datetime.fromtimestamp(nxt, timezone.utc).hour, 6)
        self.assertEqual(schedule_label(routine["schedule"]), "Tous les jours à 08:00")
        self.assertEqual(schedule_label({"type": "weekly", "time": "18:00", "days": [5, 6]}), "Le week-end à 18:00")
        self.assertEqual(schedule_label({"type": "once", "time": "09:15", "date": "2026-12-24"}), "Une fois le 24/12/2026 à 09:15")
        self.assertEqual(schedule_label({"type": "none"}), "Sans horaire")
        weekend = {"schedule": {"type": "weekly", "time": "10:00", "days": [5, 6]}}
        slots = slots_between(weekend, brussels(2026, 12, 7, 0, 0), brussels(2026, 12, 14, 0, 0))
        self.assertEqual(slots, [brussels(2026, 12, 12, 10, 0), brussels(2026, 12, 13, 10, 0)])

    def test_new_routine_does_not_run_a_slot_already_passed_today(self):
        store = Routines(self.path)
        store.create("b1", {"name": "Tôt", "instruction": "x", "schedule": {"type": "weekly", "time": "08:00"}}, now=brussels(2026, 12, 8, 9, 0))
        self.assertEqual(store.due(brussels(2026, 12, 8, 9, 1)), [])
        self.assertEqual(len(store.due(brussels(2026, 12, 9, 8, 0))), 1)

    def test_restart_keeps_slots_and_catches_up_once(self):
        store = Routines(self.path)
        routine = store.create("b1", {"name": "Soir", "instruction": "x", "schedule": {"type": "weekly", "time": "20:00"}}, now=brussels(2026, 12, 7, 12, 0))
        # Server stopped before 20:00, back at 21:00 the same day: the missed slot runs once.
        restarted = Routines(self.path)
        self.assertEqual(restarted.due(brussels(2026, 12, 7, 21, 0)), [(routine["id"], brussels(2026, 12, 7, 20, 0))])
        self.assertEqual(Routines(self.path).due(brussels(2026, 12, 7, 21, 5)), [])
        # Stopped for three days: one catch-up run only if recent; here the latest slot is too old? 8 Dec 20:00 ... back 11 Dec 21:00 -> too old.
        # Back at 03:00, more than 6 hours after the last 20:00 slot: nothing is caught up.
        self.assertEqual(Routines(self.path).due(brussels(2026, 12, 11, 3, 0)), [])
        # The next evening runs normally.
        self.assertEqual(len(Routines(self.path).due(brussels(2026, 12, 12, 20, 0))), 1)

    def test_disabled_routine_and_once(self):
        store = Routines(self.path)
        weekly = store.create("b1", {"name": "Off", "instruction": "x", "schedule": {"type": "weekly", "time": "08:00"}}, now=brussels(2026, 12, 7, 7, 0))
        store.set_enabled(weekly["id"], False, now=brussels(2026, 12, 7, 7, 30))
        self.assertEqual(store.due(brussels(2026, 12, 7, 8, 5)), [])
        # Re-enabled after the slot: the missed slot is not run.
        store.set_enabled(weekly["id"], True, now=brussels(2026, 12, 7, 9, 0))
        self.assertEqual(store.due(brussels(2026, 12, 7, 9, 1)), [])
        once = store.create("b1", {"name": "Une fois", "instruction": "x", "schedule": {"type": "once", "time": "14:00", "date": "2026-12-08"}}, now=brussels(2026, 12, 7, 9, 0))
        self.assertEqual(once["next_run"], brussels(2026, 12, 8, 14, 0))
        self.assertEqual([d for d in store.due(brussels(2026, 12, 8, 13, 59)) if d[0] == once["id"]], [])
        self.assertEqual(store.due(brussels(2026, 12, 8, 14, 0)), [(once["id"], brussels(2026, 12, 8, 14, 0))])
        after = store.get(once["id"], now=brussels(2026, 12, 8, 14, 1))
        self.assertFalse(after["enabled"])
        self.assertTrue(after["once_done"])
        self.assertIsNone(after["next_run"])
        self.assertEqual([d for d in store.due(brussels(2026, 12, 9, 14, 0)) if d[0] == once["id"]], [])

    def test_validation(self):
        store = Routines(self.path)
        with self.assertRaises(ValueError):
            store.create("b1", {"name": "", "instruction": "x"})
        with self.assertRaises(ValueError):
            store.create("b1", {"name": "a", "instruction": " "})
        with self.assertRaises(ValueError):
            store.create("b1", {"name": "a", "instruction": "x", "schedule": {"type": "weekly", "time": "25:00"}})
        with self.assertRaises(ValueError):
            store.create("b1", {"name": "a", "instruction": "x", "schedule": {"type": "weekly", "time": "08:00", "days": []}})
        with self.assertRaises(ValueError):
            store.create("b1", {"name": "a", "instruction": "x", "schedule": {"type": "once", "time": "08:00", "date": "demain"}})

    def test_secret(self):
        store = Routines(self.path)
        routine = store.create("b1", {"name": "Hook", "instruction": "x"})
        self.assertIsNotNone(store.check_secret(routine["id"], routine["secret"]))
        self.assertIsNone(store.check_secret(routine["id"], "faux"))
        self.assertIsNone(store.check_secret(routine["id"], ""))
        self.assertIsNone(store.check_secret("r999", routine["secret"]))
        old = routine["secret"]
        renewed = store.new_secret(routine["id"])
        self.assertNotEqual(renewed["secret"], old)
        self.assertIsNone(store.check_secret(routine["id"], old))
        store.update(routine["id"], {"trigger": False})
        self.assertIsNone(store.check_secret(routine["id"], renewed["secret"]))


class FakeModel:
    def __init__(self):
        self.calls: list[list[dict]] = []
        self.fail = False
        self.gate = None

    def post(self, base_url, api_key, model, messages, tools=None):
        self.calls.append(messages)
        if self.gate is not None:
            self.gate.wait(10)
        if self.fail:
            raise RuntimeError("modèle indisponible")
        users = [m["content"] for m in messages if m["role"] == "user"]
        return "résultat pour : " + (users[-1] if users else "")[-60:]


class RoutineHttpTests(unittest.TestCase):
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
        self.model = FakeModel()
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

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None, who="owner", headers=None, raw=None):
        data = raw.encode() if raw is not None else (json.dumps(body).encode() if body is not None else None)
        head = {"Content-Type": "application/json", "Cookie": self.cookies[who]}
        head.update(headers or {})
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookies[who] = got.split(";", 1)[0]
        text = res.read().decode("utf-8")
        try:
            payload = json.loads(text)
        except ValueError:
            payload = {"text": text}
        payload["_status"] = res.status if hasattr(res, "status") else res.code
        return payload

    def bots(self):
        return self.call("/v1/studio")["bots"]

    def create(self, **fields):
        body = {"bot_id": self.bots()[0]["id"], "name": "Résumé", "instruction": "Fais le résumé"}
        body.update(fields)
        return self.call("/v1/routines", body)

    def history(self, routine_id):
        return self.call("/v1/routines?id=" + routine_id)["history"]

    def chat(self, chat_id):
        return self.call("/v1/chats?id=" + chat_id)["chat"]

    def test_create_list_edit_disable_delete(self):
        created = self.create(schedule={"type": "weekly", "time": "8:05", "days": [0, 1, 2, 3, 4]})
        self.assertEqual(created["_status"], 200)
        routine = created["routine"]
        self.assertEqual(routine["schedule"]["time"], "08:05")
        self.assertTrue(routine["secret"])
        bot_id = routine["bot_id"]
        listed = self.call("/v1/routines?bot=" + bot_id)["routines"]
        self.assertEqual([r["id"] for r in listed], [routine["id"]])
        edited = self.call("/v1/routines/update", {"id": routine["id"], "name": "Résumé du soir", "schedule": {"type": "weekly", "time": "19:00", "days": [6]}})
        self.assertEqual(edited["routine"]["name"], "Résumé du soir")
        self.assertEqual(edited["routine"]["schedule_label"], "dim. à 19:00")
        off = self.call("/v1/routines/enable", {"id": routine["id"], "enabled": False})
        self.assertFalse(off["routine"]["enabled"])
        self.assertEqual(self.call("/v1/routines/update", {"id": routine["id"], "name": ""})["_status"], 400)
        self.assertEqual(self.call("/v1/routines/delete", {"id": routine["id"]})["_status"], 200)
        self.assertEqual(self.call("/v1/routines?bot=" + bot_id)["routines"], [])
        self.assertEqual(self.call("/v1/routines?id=" + routine["id"])["_status"], 404)
        self.assertEqual(self.create(bot_id="b999")["_status"], 404)

    def test_manual_run_posts_in_routine_discussion_and_records_history(self):
        routine = self.create()["routine"]
        ran = self.call("/v1/routines/run", {"id": routine["id"]})
        run = ran["run"]
        self.assertEqual(run["status"], "ok")
        self.assertEqual(run["reason"], "manual")
        self.assertGreaterEqual(run["duration_ms"], 0)
        self.assertIn("résultat pour", run["result"])
        chat = self.chat(run["chat_id"])
        self.assertEqual(chat["title"], "Routine · Résumé")
        self.assertEqual([m["role"] for m in chat["messages"]], ["user", "assistant"])
        self.assertIn("Fais le résumé", chat["messages"][0]["text"])
        self.assertTrue(chat["unread"])
        # The notification list knows about the reply.
        replies = self.call("/v1/studio")["replies"]
        self.assertTrue(any(r.get("chat_id") == run["chat_id"] for r in replies))
        history = self.history(routine["id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["id"], run["id"])
        # Fresh context: a second passage does not carry the first one.
        self.call("/v1/routines/run", {"id": routine["id"]})
        last_call = self.model.calls[-1]
        self.assertEqual(len([m for m in last_call if m["role"] == "assistant"]), 0)
        self.assertEqual(len(self.history(routine["id"])), 2)
        # History survives a reload from disk.
        stored = json.loads((self.home / "routines.json").read_text(encoding="utf-8"))
        self.assertEqual(len(stored["runs"]), 2)

    def test_webhook_needs_its_secret(self):
        routine = self.create()["routine"]
        rid, secret = routine["id"], routine["secret"]
        self.assertEqual(self.call("/hooks/routines/" + rid)["_status"], 404)
        self.assertEqual(self.call("/hooks/routines/" + rid + "/mauvais")["_status"], 404)
        self.assertEqual(self.call("/hooks/routines/" + rid + "?token=mauvais")["_status"], 404)
        self.assertEqual(self.history(rid), [])
        self.assertEqual(self.model.calls, [])
        ok = self.call("/hooks/routines/" + rid + "/" + secret, raw="alerte: porte ouverte")
        self.assertEqual(ok["_status"], 200)
        self.assertEqual(ok["run"]["status"], "ok")
        self.assertEqual(self.call("/hooks/routines/" + rid + "?token=" + secret)["run"]["status"], "ok")
        self.assertEqual(self.call("/hooks/routines/" + rid, headers={"X-AlwaysBot-Secret": secret})["run"]["status"], "ok")
        history = self.history(rid)
        self.assertEqual([h["reason"] for h in history], ["trigger", "trigger", "trigger"])
        self.assertIn("alerte: porte ouverte", history[-1]["result"])
        # Trigger switched off: the URL no longer works.
        self.call("/v1/routines/update", {"id": rid, "trigger": False})
        self.assertEqual(self.call("/hooks/routines/" + rid + "/" + secret)["_status"], 404)
        self.assertEqual(len(self.history(rid)), 3)

    def test_paused_bot_does_not_run_its_routines(self):
        routine = self.create()["routine"]
        self.call("/v1/bots/pause", {"id": routine["bot_id"], "paused": True})
        ran = self.call("/v1/routines/run", {"id": routine["id"]})["run"]
        self.assertEqual(ran["status"], "paused")
        hook = self.call("/hooks/routines/" + routine["id"] + "/" + routine["secret"])
        self.assertEqual(hook["run"]["status"], "paused")
        self.assertEqual(self.model.calls, [])
        history = self.history(routine["id"])
        self.assertEqual([(h["reason"], h["status"]) for h in history], [("trigger", "paused"), ("manual", "paused")])
        self.call("/v1/bots/pause", {"id": routine["bot_id"], "paused": False})
        self.assertEqual(self.call("/v1/routines/run", {"id": routine["id"]})["run"]["status"], "ok")

    def test_disabled_routine_webhook_is_skipped_and_error_is_recorded(self):
        routine = self.create()["routine"]
        self.call("/v1/routines/enable", {"id": routine["id"], "enabled": False})
        hook = self.call("/hooks/routines/" + routine["id"] + "/" + routine["secret"])
        self.assertEqual(hook["run"]["status"], "skipped")
        # Manual run still works when disabled.
        self.model.fail = True
        ran = self.call("/v1/routines/run", {"id": routine["id"]})["run"]
        self.assertEqual(ran["status"], "error")
        self.assertTrue(ran["error"])
        chat = self.chat(ran["chat_id"])
        self.assertIn("n'a pas pu répondre", chat["messages"][-1]["text"])

    def test_draft_mode_keeps_the_result_as_draft(self):
        routine = self.create()["routine"]
        self.call("/v1/send-mode", {"mode": "draft"})
        ran = self.call("/v1/routines/run", {"id": routine["id"]})["run"]
        self.assertEqual(ran["status"], "draft")
        chat = self.chat(ran["chat_id"])
        self.assertEqual([m["role"] for m in chat["messages"]], ["user"])
        self.assertIn("résultat pour", chat["draft"])

    def test_invited_person_cannot_manage_routines(self):
        routine = self.create()["routine"]
        project = self.call("/v1/projects", {"name": "Partagé"})["project"]
        invited = self.call("/v1/projects/invite", {"project": project["id"], "who": "Luan"})
        token = invited["member"]["invite_token"]
        self.cookies["guest"] = ""
        self.call("/v1/invite/accept", {"token": token}, who="guest")
        self.assertEqual(self.call("/v1/routines?bot=" + routine["bot_id"], who="guest")["_status"], 403)
        self.assertEqual(self.call("/v1/routines/run", {"id": routine["id"]}, who="guest")["_status"], 403)
        self.assertEqual(self.call("/v1/routines/delete", {"id": routine["id"]}, who="guest")["_status"], 403)

    def test_scheduler_runs_a_due_routine_once_in_the_background(self):
        routine = self.create(schedule={"type": "weekly", "time": "08:00"})["routine"]
        path = self.home / "routines.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        # Pretend the routine was last checked two minutes ago, and its time came one minute ago.
        for item in data["routines"]:
            if item["id"] == routine["id"]:
                item["checked_until"] = time.time() - 120
                item["schedule"] = {"type": "weekly", "time": time.strftime("%H:%M", time.localtime(time.time() - 60)), "days": [0, 1, 2, 3, 4, 5, 6]}
        path.write_text(json.dumps(data), encoding="utf-8")
        # The scheduler checks every 15 seconds.
        deadline = time.time() + 25
        while time.time() < deadline and not self.history(routine["id"]):
            time.sleep(0.2)
        history = self.history(routine["id"])
        self.assertEqual([(h["reason"], h["status"]) for h in history], [("schedule", "ok")])
        time.sleep(16)
        self.assertEqual(len(self.history(routine["id"])), 1)


if __name__ == "__main__":
    unittest.main()

"""Journal: invitations, spending and sends, kept without secrets."""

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
from zoneinfo import ZoneInfo

from alwaysbot.backup import backup
from alwaysbot.journal import Journal
from alwaysbot.studio import OWNER, Studio
from alwaysbot import provider


def _studio():
    tmp = tempfile.TemporaryDirectory()
    studio = Studio(Path(tmp.name) / "studio.json")
    return tmp, studio


def _actions(entries, kind):
    return [item["action"] for item in entries if item["kind"] == kind]


class JournalStoreTests(unittest.TestCase):
    def test_entries_keep_their_time_and_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.json"
            journal = Journal(path)
            moment = datetime(2026, 12, 12, 15, 4, tzinfo=ZoneInfo("Europe/Brussels")).timestamp()
            saved = journal.add({"kind": "invite", "action": "create", "summary": "Propriétaire a invité Luan."}, now=moment)
            self.assertEqual(saved["when"], "12/12/2026 15:04")
            self.assertEqual(saved["at"], int(moment))
            again = Journal(path)
            found = again.entries()
            self.assertEqual(found[0]["id"], saved["id"])
            self.assertEqual(found[0]["summary"], "Propriétaire a invité Luan.")
            self.assertEqual(again.entries("spend"), [])
            self.assertEqual(again.entries("invite"), found)

    def test_secrets_are_dropped_before_they_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.json"
            secret = "sk-live-" + ("A" * 24)
            journal = Journal(path)
            journal.add({
                "kind": "send",
                "action": "direct",
                "summary": "envoi " + secret + " mot de passe hunter2",
                "password": "hunter2",
                "token": secret,
                "invite_token": secret,
                "text": "le message entier " + secret,
                "api_key": secret,
            })
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn(secret, raw)
            self.assertNotIn("hunter2", raw)
            self.assertNotIn("password", raw)
            self.assertNotIn("invite_token", raw)
            self.assertNotIn("api_key", raw)
            self.assertNotIn("le message entier", raw)
            self.assertEqual(journal.entries()[0]["action"], "direct")


class JournalStudioTests(unittest.TestCase):
    def test_invitations_record_create_accept_role_and_reject(self):
        tmp, studio = _studio()
        with tmp:
            project = studio.add_project("Cabinet")
            member = studio.invite(project["id"], OWNER, "Luan")
            token = member["invite_token"]
            session = studio.open_invite_session(token)
            self.assertTrue(session)
            studio.set_member_role(project["id"], OWNER, "luan", "manager")
            studio.set_member_role(project["id"], OWNER, "luan", "collaborator")
            studio.remove_member(project["id"], OWNER, "luan")
            entries = studio.journal_feed(OWNER)["entries"]
            invite = [item for item in entries if item["kind"] == "invite"]
            self.assertEqual(
                [item["action"] for item in invite],
                ["reject", "role", "role", "accept", "create"],
            )
            self.assertEqual(invite[-1]["who"], "Luan")
            self.assertIn("Collaborateur", invite[-1]["summary"])
            self.assertIn("Manager", invite[2]["summary"])
            self.assertEqual(invite[3]["how"], "lien")
            self.assertIn("rejeté", invite[0]["summary"])
            self.assertTrue(all(item["at"] and item["when"] for item in invite))
            raw = (Path(tmp.name) / "journal.json").read_text(encoding="utf-8")
            self.assertNotIn(token, raw)
            self.assertNotIn(session, raw)
            self.assertNotIn("invite_token", raw)
            again = Studio(studio.path)
            self.assertEqual(again.journal_feed(OWNER)["entries"][0]["id"], entries[0]["id"])

    def test_opening_a_project_and_an_email_are_recorded_once_each_way(self):
        tmp, studio = _studio()
        with tmp:
            project = studio.add_project("Cabinet")
            bot = studio.view()["bots"][0]
            studio.invite(project["id"], OWNER, "Luan")
            studio.open_chat(bot["id"], project["id"], "luan")
            opened = [item for item in studio.journal_feed(OWNER)["entries"] if item["action"] == "open"]
            self.assertEqual(len(opened), 1)
            self.assertIn("Luan", opened[0]["summary"])
            studio.open_chat(bot["id"], project["id"], "luan")
            opened_again = [item for item in studio.journal_feed(OWNER)["entries"] if item["action"] == "open"]
            self.assertEqual(len(opened_again), 1)
            studio.note_invite_opened("othman@example.com", "email")
            studio.invite(project["id"], OWNER, "othman@example.com")
            # The sign-in happened before the invitation was stored: nothing to attach yet.
            self.assertFalse(any(item.get("how") == "email" for item in studio.journal_feed(OWNER)["entries"]))
            studio.note_invite_opened("Othman@Example.com", "email")
            email = [item for item in studio.journal_feed(OWNER)["entries"] if item.get("how") == "email"]
            self.assertEqual(len(email), 1)
            self.assertEqual(email[0]["action"], "accept")
            self.assertIn("email", email[0]["summary"])

    def test_a_refused_invite_is_not_recorded(self):
        tmp, studio = _studio()
        with tmp:
            project = studio.add_project("Cabinet")
            studio.invite(project["id"], OWNER, "Lea")
            studio.set_member_role(project["id"], OWNER, "lea", "collaborator")
            before = len(studio.journal_feed(OWNER)["entries"])
            with self.assertRaises(PermissionError):
                studio.invite(project["id"], "lea", "Nina")
            self.assertEqual(len(studio.journal_feed(OWNER)["entries"]), before)

    def test_spend_records_the_call_and_the_existing_warning(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            studio.set_spend_limit(bot["id"], 1000)
            studio.record_spend(
                bot["id"],
                {"prompt_tokens": 700, "completion_tokens": 100, "total_tokens": 800, "calls": 1, "cost": 0.012},
                model="MiniMax",
                actor=OWNER,
            )
            spend = [item for item in studio.journal_feed(OWNER)["entries"] if item["kind"] == "spend"]
            self.assertEqual([item["action"] for item in spend], ["warn", "call"])
            call = spend[1]
            self.assertEqual(call["bot"], bot["name"])
            self.assertEqual(call["model"], "MiniMax")
            self.assertEqual(call["tokens"], 800)
            self.assertEqual(call["prompt_tokens"], 700)
            self.assertEqual(call["completion_tokens"], 100)
            self.assertAlmostEqual(call["cost"], 0.012)
            self.assertIn("MiniMax", call["summary"])
            self.assertIn("Propriétaire", call["summary"])
            self.assertEqual(spend[0]["level"], "warn")
            self.assertIn("plafond", spend[0]["summary"])
            studio.record_spend(bot["id"], {"total_tokens": 50, "calls": 1}, model="MiniMax")
            warns = [item for item in studio.journal_feed(OWNER, "spend")["entries"] if item["action"] == "warn"]
            self.assertEqual(len(warns), 1)
            studio.record_spend(bot["id"], {"total_tokens": 200, "calls": 1, "estimated_calls": 1}, model="DeepSeek")
            warns = [item for item in studio.journal_feed(OWNER, "spend")["entries"] if item["action"] == "warn"]
            self.assertEqual(warns[0]["level"], "over")
            self.assertEqual(len(warns), 2)
            self.assertIsNone(studio.record_spend(bot["id"], {"total_tokens": 5}))
            raw = (Path(tmp.name) / "journal.json").read_text(encoding="utf-8")
            self.assertNotIn("api_key", raw)

    def test_provider_cost_is_kept_when_the_model_reports_it(self):
        def post(base_url, api_key, model, messages, tools=None):
            return {
                "role": "assistant",
                "content": "ok",
                "_alwaysbot_usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4, "cost": 0.02},
            }

        provider.start_meter()
        provider.complete([{"base_url": "x", "model": "MiniMax-M2", "api_key": "k"}], [{"role": "user", "content": "hi"}], post=post)
        got = provider.take_meter()
        self.assertAlmostEqual(got["cost"], 0.02)
        self.assertEqual(got["total_tokens"], 4)

    def test_direct_and_draft_sends_do_not_keep_the_message(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            project = studio.add_project("Cabinet")
            chat = studio.open_chat(bot["id"], project["id"])
            secret = "sk-live-" + ("B" * 24)
            password = "hunter2-mot-de-passe"
            studio.enqueue(chat["id"], "Bonjour " + secret + " " + password)
            studio.note_send(OWNER, chat["id"], "direct", chars=len(secret) + len(password))
            studio.note_send(OWNER, chat["id"], "draft", chars=12)
            studio.note_send(OWNER, chat["id"], "connector", chars=4, connector="gmail")
            sends = [item for item in studio.journal_feed(OWNER, "send")["entries"]]
            self.assertEqual([item["action"] for item in sends], ["connector", "draft", "direct"])
            self.assertEqual(sends[0]["connector"], "gmail")
            self.assertIn("Gmail", sends[0]["summary"])
            self.assertIn("brouillon", sends[1]["summary"])
            self.assertIn(bot["name"], sends[2]["summary"])
            self.assertNotIn("text", sends[2])
            raw = (Path(tmp.name) / "journal.json").read_text(encoding="utf-8")
            self.assertNotIn(secret, raw)
            self.assertNotIn(password, raw)
            self.assertNotIn("Bonjour", raw)
            with tempfile.TemporaryDirectory() as dest_root:
                made = backup(Path(tmp.name), Path(dest_root))
                copy = (made / "data" / "journal.json").read_text(encoding="utf-8")
            self.assertNotIn(secret, copy)
            self.assertNotIn(password, copy)
            self.assertIn("brouillon", copy)

    def test_access_follows_the_roles(self):
        tmp, studio = _studio()
        with tmp:
            project = studio.add_project("Cabinet")
            other = studio.add_project("Perso")
            studio.invite(project["id"], OWNER, "Marc")
            studio.invite(project["id"], OWNER, "Lea")
            studio.set_member_role(project["id"], OWNER, "marc", "manager")
            bot = studio.view()["bots"][0]
            studio.record_spend(bot["id"], {"total_tokens": 10, "calls": 1}, model="MiniMax")
            chat = studio.open_chat(bot["id"])
            studio.note_send(OWNER, chat["id"], "direct", chars=3)
            manager = studio.journal_feed("marc")
            self.assertTrue(manager["entries"])
            self.assertTrue(all(item["kind"] == "invite" and item["project_id"] == project["id"] for item in manager["entries"]))
            self.assertEqual(studio.journal_feed("marc", "spend")["entries"], [])
            self.assertEqual(studio.journal_feed("marc", "send")["entries"], [])
            with self.assertRaises(PermissionError):
                studio.journal_feed("lea")
            with self.assertRaises(PermissionError):
                studio.journal_feed("marc", project_id=other["id"])
            owner = studio.journal_feed(OWNER)
            self.assertIn("spend", {item["kind"] for item in owner["entries"]})
            self.assertIn("send", {item["kind"] for item in owner["entries"]})
            only = studio.journal_feed(OWNER, "invite", project["id"])
            self.assertTrue(only["entries"])
            self.assertTrue(all(item["kind"] == "invite" and item["project_id"] == project["id"] for item in only["entries"]))


class JournalHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "MiniMax-M2", "api_key": "k"}},
        }), encoding="utf-8")
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
        bot._post = lambda base_url, api_key, model, messages, tools=None: {
            "role": "assistant",
            "content": "ok",
            "_alwaysbot_usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6, "cost": 0.001},
        }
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
        self.cookies = {}
        self.call("owner", "/v1/me")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, who, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json", "Cookie": self.cookies.get(who, "")}
        head.update(headers or {})
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookies[who] = got.split(";", 1)[0]
        raw = res.read().decode("utf-8")
        if path == "/" or raw[:1] not in "{[":
            return {"_status": getattr(res, "status", None) or res.code, "_html": raw}
        payload = json.loads(raw or "{}")
        payload["_status"] = getattr(res, "status", None) or res.code
        return payload

    def test_owner_sees_the_journal_and_a_guest_does_not(self):
        page = self.call("owner", "/")
        self.assertEqual(page["_status"], 200)
        self.assertIn('id="open-journal"', page["_html"])
        self.assertIn("Invitations", page["_html"])
        self.assertIn("Dépenses", page["_html"])
        self.assertIn("Envois", page["_html"])
        self.assertIn('project.mine === "manager"', page["_html"])
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        invited = self.call("owner", "/v1/projects/invite", {"project": project["id"], "who": "Luan"})
        self.call("guest", "/v1/invite/accept", {"token": invited["member"]["invite_token"]})
        denied = self.call("guest", "/v1/journal")
        self.assertEqual(denied["_status"], 403)
        self.call("owner", "/v1/projects/members/role", {"project": project["id"], "member": "luan", "role": "manager"})
        # A new session, so the role change is the one this link opens.
        self.cookies["guest"] = ""
        self.call("guest", "/v1/invite/accept", {"token": invited["member"]["invite_token"]})
        allowed = self.call("guest", "/v1/journal")
        self.assertEqual(allowed["_status"], 200)
        self.assertTrue(all(item["kind"] == "invite" for item in allowed["entries"]))
        self.assertNotIn(invited["member"]["invite_token"], json.dumps(allowed))
        secret = "sk-live-" + ("C" * 24)
        password = "motdepasse-journal"
        bot_id = self.call("owner", "/v1/studio")["bots"][0]["id"]
        chat = self.call("owner", "/v1/chats", {"bot_id": bot_id})["chat"]
        direct = self.call("owner", "/v1/chat", {"message": secret + " " + password, "chat_id": chat["id"], "thread": chat["id"]})
        self.assertEqual(direct["_status"], 200)
        self.call("owner", "/v1/send-mode", {"mode": "draft"})
        other = self.call("owner", "/v1/chats", {"bot_id": bot_id})["chat"]
        self.call("owner", "/v1/chats/draft", {"id": other["id"], "text": password + " " + secret})
        sent = self.call("owner", "/v1/chats/draft/send", {"id": other["id"]})
        self.assertEqual(sent["_status"], 200)
        feed = self.call("owner", "/v1/journal?kind=send")
        actions = [item["action"] for item in feed["entries"]]
        self.assertIn("direct", actions)
        self.assertIn("draft", actions)
        blob = json.dumps(feed)
        self.assertNotIn(secret, blob)
        self.assertNotIn(password, blob)
        stranger = {"Tailscale-User-Login": "othman@example.com"}
        self.call("owner", "/v1/projects/invite", {"project": project["id"], "who": "othman@example.com"})
        self.call("mail", "/v1/me", headers=stranger)
        owner = self.call("owner", "/v1/journal?kind=invite")
        self.assertTrue(any(item.get("how") == "email" for item in owner["entries"]))
        spend = {}
        for _ in range(40):
            spend = self.call("owner", "/v1/journal?kind=spend")
            if any(item.get("action") == "call" and item.get("tokens") for item in spend.get("entries") or []):
                break
            time.sleep(0.05)
        self.assertTrue(any(item["action"] == "call" and item.get("model") for item in spend["entries"]))
        self.assertTrue(any(item.get("tokens") for item in spend["entries"]))

"""Erase one person's data. Accounting stays for the legal period, backups do not bring the rest back."""

import argparse
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import alwaysbot.__main__ as main_module
from alwaysbot.backup import backup, restore
from alwaysbot.coffre import Coffre
from alwaysbot.erasure import mentions, plus_years, preview, reapply
from alwaysbot.journal import Journal
from alwaysbot.studio import OWNER, Studio

PHRASE = "phrase-secrete-XYZZY"
WHEN = datetime(2026, 6, 15, 12, 0, tzinfo=ZoneInfo("Europe/Brussels")).timestamp()


def _studio():
    tmp = tempfile.TemporaryDirectory()
    studio = Studio(Path(tmp.name) / "studio.json")
    return tmp, studio


def _texts(root: Path, skip: set[str] | None = None) -> str:
    skip = skip or set()
    parts = []
    if not root.exists():
        return ""
    for path in root.rglob("*"):
        if not path.is_file() or path.name in skip:
            continue
        try:
            parts.append(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            continue
    return "\n".join(parts)


class ErasureTests(unittest.TestCase):
    def test_word_boundary_does_not_match_a_longer_word(self):
        person = {"id": "luan", "names": ["Luan"], "needles": ["luan"]}
        self.assertTrue(mentions("Luan arrive demain", person))
        self.assertTrue(mentions("écrire à luan@example.com", {"id": "luan@example.com", "names": ["luan@example.com"]}))
        self.assertFalse(mentions("le calendrier lunaire", person))

    def test_owner_erases_the_person_and_keeps_reduced_accounting(self):
        tmp, studio = _studio()
        with tmp:
            home = Path(tmp.name)
            project = studio.add_project("Cabinet")
            member = studio.invite(project["id"], OWNER, "Luan")
            self.assertIn("invite_token", member)
            bot_id = studio._read()["bots"][0]["id"]
            private = studio.open_chat(bot_id, project["id"], "Luan")
            studio.add_message(private["id"], "user", "Bonjour " + PHRASE)
            studio.add_message(private["id"], "assistant", "Réponse avec " + PHRASE)
            own = studio.open_chat(bot_id, project["id"], OWNER)
            studio.add_message(own["id"], "user", "On parle de Luan demain, pas du calendrier lunaire")
            studio.room_post(project["id"], "Luan", "Dans la pièce " + PHRASE)
            studio.remember(bot_id, "Luan aime le thé")
            studio.remember(bot_id, "le calendrier lunaire reste")
            studio.add_project_memory(project["id"], OWNER, "Luan paie la TVA")
            studio.add_project_memory(project["id"], OWNER, "Taux de TVA 21 pour cent")
            files = home / "projects" / project["id"] / "files"
            files.mkdir(parents=True)
            (files / "note-luan.txt").write_text("note " + PHRASE, encoding="utf-8")
            (files / "Luan.png").write_bytes(b"photo-luan")
            (files / "compte.txt").write_text("Compte de Luan " + PHRASE, encoding="utf-8")
            (files / "bilan.txt").write_text("le calendrier lunaire", encoding="utf-8")
            (files / "lunar.txt").write_text("pas la personne", encoding="utf-8")
            coffre = Coffre.for_home(home)
            coffre.put("Luan.png", b"coffre-photo-luan")
            coffre.put("secret.txt", ("Note de Luan " + PHRASE).encode("utf-8"))
            coffre.put("autre.txt", b"rien a voir")
            studio.record_spend(bot_id, {
                "prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18, "calls": 1, "cost": 0.02,
            }, now=WHEN, model="MiniMax-M2", actor="Luan")
            studio.record_spend(bot_id, {
                "prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4, "calls": 1,
            }, now=WHEN, model="MiniMax-M2", actor=OWNER)
            shown = preview(home, "luan", aliases=["Luan"], years=7, now=WHEN)
            self.assertEqual(shown["person"]["name"], "Luan")
            self.assertGreaterEqual(shown["kept"]["count"], 1)
            self.assertEqual(shown["kept"]["until"], "15/06/2033")
            self.assertEqual(shown["kept"]["years"], 7)
            self.assertIn("montants", shown["kept"]["what"].lower())
            self.assertIn("Belgique", shown["law"])
            self.assertFalse(shown["already"])
            labels = " ".join(item["label"] for item in shown["erased"])
            self.assertIn("discussion", labels)
            self.assertIn("message", labels)
            self.assertIn("mémoire", labels)
            self.assertIn("photo", labels)
            self.assertIn("fichier", labels)
            self.assertIn("accès", labels)
            self.assertNotIn(PHRASE, json.dumps(shown))

            with self.assertRaises(ValueError):
                studio.erase_person(OWNER, "Luan", "")
            self.assertTrue(any(m["id"] == "luan" for p in studio._read()["projects"] for m in p["members"]))
            with self.assertRaises(PermissionError):
                studio.erase_person("luan", "luan", "effacer")
            with self.assertRaises(PermissionError):
                studio.erase_person(OWNER, "owner", "effacer")

            # Outside the data folder, so the erasure does not walk into the copy.
            dest_keep = tempfile.TemporaryDirectory()
            self.addCleanup(dest_keep.cleanup)
            dest = Path(dest_keep.name)
            made = backup(home, dest, kind="manual")
            result = studio.erase_person(OWNER, "Luan", "effacer")
            self.assertIn("15/06/2033", result["summary"])
            self.assertNotIn(PHRASE, result["summary"])
            self.assertNotIn("Luan", result["summary"])

            blob = _texts(home, skip={"erasures.json"})
            self.assertNotIn(PHRASE, blob)
            self.assertNotIn("Luan", blob)
            self.assertNotIn("aime le thé", blob)
            self.assertIn("lunaire", blob)
            self.assertIn("Taux de TVA", blob)
            self.assertTrue((files / "bilan.txt").is_file())
            self.assertTrue((files / "lunar.txt").is_file())
            self.assertFalse((files / "note-luan.txt").exists())
            self.assertFalse((files / "Luan.png").exists())
            self.assertFalse((files / "compte.txt").exists())
            names = [item["name"] for item in coffre.public_list()]
            self.assertEqual(names, ["autre.txt"])
            data = studio._read()
            self.assertFalse(any(m["id"] == "luan" for p in data["projects"] for m in p["members"]))
            self.assertFalse(any(c.get("member") == "luan" for c in data["chats"]))
            self.assertNotIn("invite_token", json.dumps(data))
            room = (data.get("rooms") or {}).get(project["id"], {}).get("messages") or []
            self.assertFalse(any(PHRASE in json.dumps(message) for message in room))
            register = json.loads((home / "erasures.json").read_text(encoding="utf-8"))
            self.assertNotIn(PHRASE, json.dumps(register))
            self.assertIn("Luan", json.dumps(register["people"][0]["names"]))
            self.assertNotIn("text", json.dumps(register["people"][0]["accounting"]))
            journal = Journal(home / "journal.json").entries()
            raw_journal = (home / "journal.json").read_text(encoding="utf-8")
            self.assertNotIn("Luan", raw_journal)
            self.assertNotIn(PHRASE, raw_journal)
            erasures = [item for item in journal if item["kind"] == "erase"]
            self.assertEqual(len(erasures), 1)
            self.assertIn("15/06/2033", erasures[0]["summary"])
            self.assertNotIn("Luan", erasures[0]["summary"])
            kept = [item for item in journal if item["kind"] == "spend" and item.get("retained")]
            self.assertTrue(kept)
            self.assertEqual(kept[0]["tokens"], 18)
            self.assertEqual(kept[0]["cost"], 0.02)
            self.assertEqual(kept[0]["model"], "MiniMax-M2")
            self.assertNotIn("actor_name", kept[0])
            self.assertGreater(kept[0]["retain_until"], int(WHEN))
            owner_spend = [item for item in journal if item["kind"] == "spend" and not item.get("retained")]
            self.assertTrue(any("Propriétaire" in item["summary"] for item in owner_spend))
            again = preview(home, "luan", aliases=["Luan"], years=7, now=WHEN)
            self.assertTrue(again["already"])
            studio.erase_person(OWNER, "Luan", "effacer")
            self.assertEqual(len(Journal(home / "journal.json").entries("erase")), 1)

            restored = restore(home, dest, made.name)
            self.assertTrue(restored["ok"])
            after = _texts(home, skip={"erasures.json"})
            self.assertNotIn(PHRASE, after)
            self.assertNotIn("Luan", after)
            self.assertIn("lunaire", (home / "studio.json").read_text(encoding="utf-8"))
            revived = Journal(home / "journal.json").entries("spend")
            retained = [item for item in revived if item.get("retained")]
            self.assertTrue(any(item.get("tokens") == 18 for item in retained))
            self.assertNotIn("Luan", (home / "journal.json").read_text(encoding="utf-8"))
            self.assertFalse(any(c.get("member") == "luan" for c in studio._read()["chats"]))

            later = plus_years(WHEN, 7) + 86400
            reapply(home, now=later)
            expired = Journal(home / "journal.json").entries("spend")
            self.assertFalse(any(item.get("retained") for item in expired))
            self.assertNotIn(PHRASE, _texts(home))

    def test_duration_is_configurable_and_defaults_to_seven_years(self):
        self.assertEqual(plus_years(WHEN, 7), int(datetime(2033, 6, 15, 12, 0, tzinfo=ZoneInfo("Europe/Brussels")).timestamp()))
        tmp, studio = _studio()
        with tmp:
            home = Path(tmp.name)
            bot_id = studio._read()["bots"][0]["id"]
            studio.record_spend(bot_id, {"total_tokens": 5, "calls": 1}, now=WHEN, model="MiniMax-M2", actor="Nora")
            os.environ["ALWAYSBOT_ACCOUNTING_YEARS"] = "3"
            try:
                shown = preview(home, "nora", aliases=["Nora"], now=WHEN)
            finally:
                os.environ.pop("ALWAYSBOT_ACCOUNTING_YEARS", None)
            self.assertEqual(shown["years"], 3)
            self.assertEqual(shown["kept"]["until"], "15/06/2029")
            self.assertIn("7 ans", shown["law"])
            os.environ["ALWAYSBOT_ACCOUNTING_YEARS"] = "non"
            try:
                fallback = preview(home, "nora", aliases=["Nora"], now=WHEN)
            finally:
                os.environ.pop("ALWAYSBOT_ACCOUNTING_YEARS", None)
            self.assertEqual(fallback["years"], 7)


class ErasureHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "MiniMax-M2", "api_key": "k"}},
        }), encoding="utf-8")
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

    def test_only_the_owner_can_open_the_screen_and_confirm(self):
        page = self.call("owner", "/")
        self.assertEqual(page["_status"], 200)
        self.assertIn('id="open-erasure"', page["_html"])
        self.assertIn("Effacer définitivement", page["_html"])
        self.assertIn("Effacer les données", page["_html"])
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        invited = self.call("owner", "/v1/projects/invite", {"project": project["id"], "who": "Luan"})
        self.call("guest", "/v1/invite/accept", {"token": invited["member"]["invite_token"]})
        denied = self.call("guest", "/v1/erasure")
        self.assertEqual(denied["_status"], 403)
        posted = self.call("guest", "/v1/erasure", {"person": "luan", "confirm": "effacer"})
        self.assertEqual(posted["_status"], 403)
        self.call("owner", "/v1/projects/members/role", {"project": project["id"], "member": "luan", "role": "manager"})
        self.cookies["guest"] = ""
        self.call("guest", "/v1/invite/accept", {"token": invited["member"]["invite_token"]})
        self.assertEqual(self.call("guest", "/v1/erasure")["_status"], 403)
        missing = self.call("owner", "/v1/erasure", {"person": "luan"})
        self.assertEqual(missing["_status"], 400)
        self.assertIn("luan", json.dumps(self.call("owner", "/v1/studio")))
        listed = self.call("owner", "/v1/erasure")
        self.assertEqual(listed["_status"], 200)
        self.assertTrue(any(person["id"] == "luan" for person in listed["people"]))
        detail = self.call("owner", "/v1/erasure?person=Luan")
        self.assertEqual(detail["person"]["name"], "Luan")
        self.assertEqual(detail["years"], 7)
        self.assertIn("backups", detail)
        done = self.call("owner", "/v1/erasure", {"person": "Luan", "confirm": "effacer"})
        self.assertEqual(done["_status"], 200)
        self.assertNotIn(invited["member"]["invite_token"], json.dumps(done))
        studio = self.call("owner", "/v1/studio")
        self.assertFalse(any(member["id"] == "luan" for project in studio["projects"] for member in project["members"]))
        feed = self.call("owner", "/v1/journal?kind=erase")
        self.assertEqual(feed["_status"], 200)
        self.assertTrue(feed["entries"])
        self.assertNotIn("Luan", json.dumps(feed["entries"]))
        self.assertNotIn(invited["member"]["invite_token"], json.dumps(feed))


if __name__ == "__main__":
    unittest.main()

"""Regular backups and restore: schedule, rotation, rights, secrets, and a damaged copy."""

import argparse
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import alwaysbot.__main__ as main_module
from alwaysbot.backup import (
    BackupError,
    backup,
    backup_now,
    list_backups,
    maybe_regular,
    restore,
    when_label,
)
from alwaysbot.studio import Studio
from alwaysbot.vault import Vault

SECRET = "clef-sauvegarde-alwaysbot-9911"


def _blob(root: Path) -> str:
    parts = []
    if not root.exists():
        return ""
    for path in root.rglob("*"):
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(parts)


class BackupScheduleTests(unittest.TestCase):
    def test_daily_copy_skips_duplicates_and_rotates(self):
        with self._home() as (home, dest):
            (home / "note.txt").write_text("v0", encoding="utf-8")
            (home / "routines.json").write_text('{"routines":[{"name":"matin"}]}', encoding="utf-8")
            files = home / "projects" / "p1" / "files"
            files.mkdir(parents=True)
            (files / "bonjour.txt").write_text("fichier du projet", encoding="utf-8")
            start = 1_700_000_000
            first = maybe_regular(home, dest, now=start, interval=86400)
            self.assertIsNotNone(first)
            self.assertTrue((first / "data" / "routines.json").is_file())
            self.assertEqual((first / "data" / "projects" / "p1" / "files" / "bonjour.txt").read_text(encoding="utf-8"), "fichier du projet")
            listed = list_backups(dest)
            self.assertEqual(listed[0]["kind"], "regular")
            self.assertEqual(listed[0]["kind_label"], "Régulière")
            self.assertEqual(listed[0]["when"], when_label(listed[0]["created"]))
            zone = ZoneInfo("Europe/Brussels")
            self.assertEqual(listed[0]["when"], datetime.fromtimestamp(listed[0]["created"], zone).strftime("%d/%m/%Y %H:%M"))
            self.assertTrue(listed[0]["size"])

            (home / "note.txt").write_text("changé trop tôt", encoding="utf-8")
            self.assertIsNone(maybe_regular(home, dest, now=start + 3600, interval=86400))
            self.assertEqual(len(list_backups(dest)), 1)

            (home / "note.txt").write_text("v0", encoding="utf-8")
            self.assertIsNone(maybe_regular(home, dest, now=start + 86400, interval=86400))
            self.assertEqual(len([item for item in list_backups(dest) if item["kind"] == "regular"]), 1)

            for index in range(8):
                (home / "note.txt").write_text("v%d" % (index + 1), encoding="utf-8")
                made = maybe_regular(home, dest, now=start + (index + 2) * 86400, interval=86400)
                self.assertIsNotNone(made)
            regular = [item for item in list_backups(dest) if item["kind"] == "regular" and item["ok"]]
            self.assertEqual(len(regular), 7)
            self.assertIn("v8", (dest / regular[0]["id"] / "data" / "note.txt").read_text(encoding="utf-8"))

            update = backup(home, dest)
            described = next(item for item in list_backups(dest) if item["id"] == update.name)
            self.assertEqual(described["kind_label"], "Avant mise à jour")
            self.assertEqual(len([item for item in list_backups(dest) if item["kind"] == "regular"]), 7)

    def test_manual_restore_safety_and_refuses_a_damaged_copy(self):
        with self._home() as (home, dest):
            (home / "note.txt").write_text("version-une", encoding="utf-8")
            (home / "studio.json").write_text('{"bots":[{"name":"Cabinet"}]}', encoding="utf-8")
            manual = backup_now(home, dest)
            self.assertEqual(manual["kind"], "manual")
            self.assertEqual(manual["kind_label"], "Manuelle")
            (home / "note.txt").write_text("version-deux", encoding="utf-8")
            restored = restore(home, dest, manual["id"])
            self.assertEqual((home / "note.txt").read_text(encoding="utf-8"), "version-une")
            safety = next(item for item in list_backups(dest) if item["id"] == restored["safety"])
            self.assertEqual(safety["kind_label"], "Sécurité")
            self.assertEqual((dest / safety["id"] / "data" / "note.txt").read_text(encoding="utf-8"), "version-deux")
            again = restore(home, dest, safety["id"])
            self.assertEqual((home / "note.txt").read_text(encoding="utf-8"), "version-deux")
            self.assertTrue(again["safety"])

            broken = backup(home, dest, kind="manual")
            before = (home / "note.txt").read_text(encoding="utf-8")
            (broken / "data" / "studio.json").write_text("{", encoding="utf-8")
            with self.assertRaises(BackupError) as caught:
                restore(home, dest, broken.name)
            self.assertIn("abîmée", str(caught.exception))
            self.assertEqual((home / "note.txt").read_text(encoding="utf-8"), before)

            manifest = json.loads((broken / "backup.json").read_text(encoding="utf-8"))
            (broken / "data" / "studio.json").write_text('{"bots":[]}', encoding="utf-8")
            manifest["complete"] = False
            (broken / "backup.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(BackupError) as caught:
                restore(home, dest, broken.name)
            self.assertIn("incomplète", str(caught.exception))
            self.assertEqual((home / "note.txt").read_text(encoding="utf-8"), before)

            partial = dest / "20200101-000000.partial"
            partial.mkdir()
            (partial / "data").mkdir()
            self.assertNotIn("20200101-000000.partial", [item["id"] for item in list_backups(dest)])
            with self.assertRaises(BackupError):
                restore(home, dest, "20200101-000000.partial")

    def test_backup_and_restore_keep_secrets_out_of_clear_text(self):
        with self._home() as (home, dest):
            vault = Vault.for_home(home)
            vault.put("MINIMAX_API_KEY", SECRET)
            (home / "note.txt").write_text("voir " + SECRET, encoding="utf-8")
            (home / "studio.json").write_text(json.dumps({"token": SECRET, "title": "Cabinet"}), encoding="utf-8")
            (home.parent / ".env").write_text("MINIMAX_API_KEY=" + SECRET + "\nPORT=8787\n", encoding="utf-8")
            made = backup_now(home, dest)
            self.assertNotIn(SECRET, _blob(dest / made["id"]))
            self.assertIn("8787", (dest / made["id"] / ".env").read_text(encoding="utf-8"))
            cipher = (dest / made["id"] / "data" / "vault.json").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, cipher)
            self.assertIn("n", cipher)

            (dest / made["id"] / "data" / "note.txt").write_text("glissé " + SECRET, encoding="utf-8")
            (dest / made["id"] / ".env").write_text("MINIMAX_API_KEY=" + SECRET + "\nPORT=8787\n", encoding="utf-8")
            (home / "note.txt").write_text("autre chose", encoding="utf-8")
            restore(home, dest, made["id"])
            self.assertNotIn(SECRET, _blob(home))
            env = (home.parent / ".env").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, env)
            self.assertIn("8787", env)
            self.assertEqual(Vault.for_home(home).get("MINIMAX_API_KEY"), SECRET)

    def test_restore_blocks_a_write_until_the_copy_is_in_place(self):
        with self._home() as (home, dest):
            studio = Studio(home / "studio.json")
            (home / "note.txt").write_text("version-une", encoding="utf-8")
            made = backup(home, dest, kind="manual")
            (home / "note.txt").write_text("version-deux", encoding="utf-8")
            entered = threading.Event()
            release = threading.Event()
            done = threading.Event()

            def hook():
                entered.set()
                self.assertTrue(release.wait(5))

            def run_restore():
                restore(home, dest, made.name, hook=hook)

            worker = threading.Thread(target=run_restore)
            worker.start()
            self.assertTrue(entered.wait(5))

            def write():
                studio.add_bot("Pendant", "rôle")
                done.set()

            writer = threading.Thread(target=write)
            writer.start()
            time.sleep(0.3)
            self.assertFalse(done.is_set())
            self.assertEqual((home / "note.txt").read_text(encoding="utf-8"), "version-deux")
            release.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertTrue(done.wait(5))
            self.assertEqual((home / "note.txt").read_text(encoding="utf-8"), "version-une")
            data = json.loads((home / "studio.json").read_text(encoding="utf-8"))
            self.assertIn("Pendant", [bot["name"] for bot in data["bots"]])

    def _home(self):
        return _Home()


class _Home:
    def __enter__(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        home = root / "data"
        home.mkdir()
        return home, root / "backups"

    def __exit__(self, *exc):
        self.tmp.cleanup()
        return False


class BackupScreenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = __import__("tempfile").TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "data"
        self.home.mkdir()
        self.dest = root / "backups"
        self._env = {
            "ALWAYSBOT_BACKUP_DEST": os.environ.get("ALWAYSBOT_BACKUP_DEST"),
            "ALWAYSBOT_BACKUP_AUTO": os.environ.get("ALWAYSBOT_BACKUP_AUTO"),
        }
        os.environ["ALWAYSBOT_BACKUP_DEST"] = str(self.dest)
        os.environ["ALWAYSBOT_BACKUP_AUTO"] = "0"
        config = self.home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key_env": "MISSING_KEY"}},
        }), encoding="utf-8")
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(self.home)))
        bot._post = lambda base_url, api_key, model, messages: "ok"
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
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def call(self, who, path, body=None, method=None):
        data = json.dumps(body).encode() if body is not None else None
        if method is None:
            method = "POST" if body is not None else "GET"
        head = {"Content-Type": "application/json", "Cookie": self.cookies.get(who, "")}
        req = urllib.request.Request(self.base + path, data=data, headers=head, method=method)
        try:
            res = urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookies[who] = got.split(";", 1)[0]
        raw = res.read().decode("utf-8")
        status = res.status if hasattr(res, "status") else res.code
        if path == "/" or (not raw.startswith("{") and not raw.startswith("[")):
            return {"_status": status, "_raw": raw}
        payload = json.loads(raw or "{}")
        payload["_status"] = status
        payload["_raw"] = raw
        return payload

    def join(self, who, pid, name):
        invited = self.call(who, "/v1/projects/invite", {"project": pid, "who": name})
        self.assertEqual(invited["_status"], 200, invited)
        token = invited["member"]["invite_token"]
        self.assertEqual(self.call(name.lower(), "/v1/invite/accept", {"token": token})["_status"], 200)

    def test_screen_manual_restore_and_rights(self):
        page = Path(__file__).resolve().parents[1] / "src" / "alwaysbot" / "page.html"
        source = page.read_text(encoding="utf-8")
        self.assertIn('id="open-backups"', source)
        self.assertIn(">Sauvegardes</button>", source)
        self.assertIn("Sauvegarder maintenant", source)
        self.assertIn(">Restaurer</button>", source)
        self.assertIn("Restaurer cette sauvegarde ?", source)
        self.assertIn("sauvegarde de sécurité", source)
        self.assertIn("isOwner()", source)
        served = self.call("owner", "/")
        self.assertIn("Sauvegarder maintenant", served["_raw"])

        made = self.call("owner", "/v1/backups", {})
        self.assertEqual(made["_status"], 200, made)
        self.assertEqual(made["backup"]["kind_label"], "Manuelle")
        self.assertNotIn(SECRET, made["_raw"])
        backup_id = made["backup"]["id"]
        added = self.call("owner", "/v1/bots", {"name": "Après sauvegarde", "role": "test"})
        self.assertEqual(added["_status"], 200, added)
        restored = self.call("owner", "/v1/backups/restore", {"id": backup_id})
        self.assertEqual(restored["_status"], 200, restored)
        self.assertTrue(restored["safety"])
        names = [bot["name"] for bot in self.call("owner", "/v1/studio")["bots"]]
        self.assertNotIn("Après sauvegarde", names)
        safety = next(item for item in self.call("owner", "/v1/backups")["backups"] if item["id"] == restored["safety"])
        self.assertEqual(safety["kind_label"], "Sécurité")
        saved = json.loads((self.dest / safety["id"] / "data" / "studio.json").read_text(encoding="utf-8"))
        self.assertIn("Après sauvegarde", [bot["name"] for bot in saved["bots"]])
        back = self.call("owner", "/v1/backups/restore", {"id": safety["id"]})
        self.assertEqual(back["_status"], 200, back)
        names = [bot["name"] for bot in self.call("owner", "/v1/studio")["bots"]]
        self.assertIn("Après sauvegarde", names)

        pid = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]["id"]
        self.join("owner", pid, "Lea")
        self.join("owner", pid, "Marc")
        self.assertEqual(self.call("owner", "/v1/projects/members/role", {"project": pid, "member": "marc", "role": "manager"})["_status"], 200)
        for who in ("lea", "marc"):
            listed = self.call(who, "/v1/backups")
            self.assertEqual(listed["_status"], 403, listed)
            self.assertIn("propriétaire", listed["error"])
            refused = self.call(who, "/v1/backups", {})
            self.assertEqual(refused["_status"], 403, refused)
            denied = self.call(who, "/v1/backups/restore", {"id": backup_id})
            self.assertEqual(denied["_status"], 403, denied)

        target = self.dest / backup_id / "data" / "studio.json"
        target.write_text("{", encoding="utf-8")
        broken = self.call("owner", "/v1/backups/restore", {"id": backup_id})
        self.assertEqual(broken["_status"], 400, broken)
        self.assertIn("abîmée", broken["error"])
        self.assertIn("Après sauvegarde", [bot["name"] for bot in self.call("owner", "/v1/studio")["bots"]])


if __name__ == "__main__":
    unittest.main()

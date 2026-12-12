"""Confidential photos and files: encrypted, owner-only, absent from backups and from the model."""

import argparse
import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from alwaysbot.backup import backup, backup_now, maybe_regular, restore
from alwaysbot.bot import Bot
from alwaysbot.coffre import MAX_BYTES, Coffre
from alwaysbot.project_files import ProjectFiles
from alwaysbot.studio import Studio
from alwaysbot.tools import execute
from alwaysbot.vault import MASK

SECRET = "PHOTO-SECRET-COFFRE-9911-abcdef-contenu"
NAME = "contrat-coffre-9911.txt"
PHOTO = "photo-secrete-9911.png"
MARKER = b"COFFRE-PNG-SECRET-9911-abcdef"
PNG = b"\x89PNG\r\n\x1a\n" + MARKER
INTRUS = b"INTRUS-SECRET-COFFRE-0000-zzzz"


def _raw(root: Path) -> bytes:
    blob = bytearray()
    if not root.exists():
        return b""
    for path in sorted(root.rglob("*")):
        if path.is_file():
            blob.extend(path.read_bytes())
            blob.extend(b"\n")
    return bytes(blob)


def _text(root: Path) -> str:
    return _raw(root).decode("utf-8", errors="ignore")


class CoffreStoreTests(unittest.TestCase):
    def test_disk_holds_ciphertext_and_the_key_is_not_beside_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "data"
            box = Coffre(home)
            saved = box.put(NAME, SECRET.encode("utf-8"))
            photo = box.put(PHOTO, PNG)
            accent = box.put("été-coffre-9911.txt", "accentué-coffre-9911".encode("utf-8"))
            raw = _raw(home)
            self.assertNotIn(SECRET.encode(), raw)
            self.assertNotIn(NAME.encode(), raw)
            self.assertNotIn(PNG, raw)
            self.assertNotIn(MARKER, raw)
            self.assertNotIn("été-coffre-9911".encode(), raw)
            self.assertNotIn("accentué-coffre-9911".encode(), raw)
            self.assertEqual((home / "coffre" / "index.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual((home / "coffre" / "blobs" / saved["id"]).stat().st_mode & 0o777, 0o600)
            self.assertEqual((home / "coffre").stat().st_mode & 0o777, 0o700)
            self.assertEqual(box.read(saved["id"]), SECRET.encode())
            self.assertEqual(box.read(photo["id"]), PNG)
            self.assertEqual(box.read(accent["id"]).decode("utf-8"), "accentué-coffre-9911")
            again = Coffre(home)
            self.assertEqual(again.read(saved["id"]), SECRET.encode())
            listed = again.public_list()
            self.assertEqual({item["name"] for item in listed}, {NAME, PHOTO, "été-coffre-9911.txt"})
            self.assertNotIn("content", listed[0])
            self.assertNotIn("bytes", listed[0])
            machine = Path("/etc/machine-id").read_text(encoding="utf-8").strip()
            self.assertNotIn(machine.encode(), raw)
            self.assertFalse(any(path.name.endswith(".key") for path in home.rglob("*")))
            self.assertIsNone(box.key_path)
            preview = box.preview(saved["id"])
            self.assertEqual(preview["kind"], "text")
            self.assertEqual(preview["text"], SECRET)
            self.assertEqual(box.preview(photo["id"])["kind"], "image")
            self.assertNotIn("text", box.preview(photo["id"]))

    def test_tamper_delete_empty_and_too_big(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Coffre(Path(tmp) / "data")
            saved = box.put(NAME, SECRET.encode())
            blob = box._blob_path(saved["id"])
            raw = bytearray(blob.read_bytes())
            raw[-1] ^= 0x01
            blob.write_bytes(bytes(raw))
            with self.assertRaises(ValueError) as caught:
                box.read(saved["id"])
            self.assertIn("abîmé", str(caught.exception))
            self.assertTrue(box.delete(saved["id"]))
            self.assertFalse(box.delete(saved["id"]))
            self.assertEqual(box.public_list(), [])
            with self.assertRaises(ValueError) as empty:
                box.put("vide.txt", b"")
            self.assertIn("vide", str(empty.exception))
            with patch("alwaysbot.coffre.MAX_BYTES", 4):
                with self.assertRaises(ValueError) as big:
                    box.put("gros.txt", b"12345")
            self.assertIn("10 Mo", str(big.exception))
            self.assertGreater(MAX_BYTES, 4)
            with self.assertRaises(ValueError):
                box.put_base64(NAME, "@@@")

    def test_fallback_key_file_is_outside_the_data_and_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "data"

            def key_file(home_path):
                return root / "cles" / "coffre.key"

            with patch("alwaysbot.vault.machine_material", return_value=b""), patch("alwaysbot.vault.key_file_for", key_file):
                box = Coffre(home)
                saved = box.put(NAME, SECRET.encode())
                self.assertTrue(box.key_path.is_file())
                self.assertEqual(box.key_path.stat().st_mode & 0o777, 0o600)
                self.assertFalse(str(box.key_path.resolve()).startswith(str(home.resolve())))
                self.assertNotIn(SECRET.encode(), box.key_path.read_bytes())
                self.assertNotIn(SECRET.encode(), _raw(home))
                self.assertEqual(box.read(saved["id"]), SECRET.encode())
                dest = root / "backups"
                made = backup(home, dest, kind="update")
                self.assertNotIn(SECRET.encode(), _raw(made))
                self.assertNotIn(NAME.encode(), _raw(made))
                self.assertFalse(any(path.name.endswith(".key") for path in made.rglob("*")))
                box.delete(saved["id"])
                restore(home, dest, made.name)
                self.assertEqual(Coffre(home).read(saved["id"]), SECRET.encode())


class CoffreBackupTests(unittest.TestCase):
    def test_every_backup_kind_has_no_plaintext_and_restore_opens_the_coffre(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "data"
            home.mkdir()
            box = Coffre(home)
            saved = box.put(NAME, SECRET.encode())
            photo = box.put(PHOTO, PNG)
            (home / "note.txt").write_text("fuite " + SECRET + " et " + NAME, encoding="utf-8")
            (home / "copie.bin").write_bytes(PNG)
            dest = root / "backups"
            start = 1_700_000_000
            regular = maybe_regular(home, dest, now=start, interval=86400)
            self.assertIsNotNone(regular)
            update = backup(home, dest, kind="update")
            manual = backup_now(home, dest)
            copies = [
                (regular, "regular"),
                (update, "update"),
                (dest / manual["id"], "manual"),
            ]
            for path, kind in copies:
                manifest = json.loads((path / "backup.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["kind"], kind)
                blob = _raw(path)
                self.assertNotIn(SECRET.encode(), blob, kind)
                self.assertNotIn(NAME.encode(), blob, kind)
                self.assertNotIn(PHOTO.encode(), blob, kind)
                self.assertNotIn(PNG, blob, kind)
                self.assertNotIn(MARKER, blob, kind)
                self.assertNotIn(SECRET, (path / "data" / "note.txt").read_text(encoding="utf-8"))
                self.assertIn(MASK, (path / "data" / "note.txt").read_text(encoding="utf-8"))
                self.assertNotIn(PNG, (path / "data" / "copie.bin").read_bytes())
                self.assertTrue((path / "data" / "coffre" / "index.json").is_file())
                self.assertTrue((path / "data" / "coffre" / "blobs" / saved["id"]).is_file())
                self.assertFalse(any(item.name.endswith(".key") for item in path.rglob("*")))

            (home / "note.txt").write_text("apres", encoding="utf-8")
            restored = restore(home, dest, regular.name)
            safety = dest / restored["safety"]
            safety_manifest = json.loads((safety / "backup.json").read_text(encoding="utf-8"))
            self.assertEqual(safety_manifest["kind"], "safety")
            safety_blob = _raw(safety)
            self.assertNotIn(SECRET.encode(), safety_blob)
            self.assertNotIn(NAME.encode(), safety_blob)
            self.assertNotIn(PNG, safety_blob)
            self.assertNotIn(MARKER, safety_blob)
            self.assertEqual((safety / "data" / "note.txt").read_text(encoding="utf-8"), "apres")

            opened = Coffre(home)
            self.assertEqual(opened.read(saved["id"]), SECRET.encode())
            self.assertEqual(opened.read(photo["id"]), PNG)
            self.assertEqual(opened.public_list()[0]["name"] in {NAME, PHOTO}, True)
            opened.delete(saved["id"])
            opened.delete(photo["id"])
            self.assertEqual(opened.public_list(), [])
            restore(home, dest, manual["id"])
            back = Coffre(home)
            self.assertEqual(back.read(saved["id"]), SECRET.encode())
            self.assertEqual(back.read(photo["id"]), PNG)
            self.assertEqual({item["name"] for item in back.public_list()}, {NAME, PHOTO})


class CoffreModelTests(unittest.TestCase):
    def test_prompt_memory_tools_and_project_files_never_receive_the_coffre(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.json"
            config.write_text(json.dumps({
                "name": "anna",
                "instructions": "Tu es un assistant.",
                "routing": {"default": {
                    "base_url": "https://example.invalid/v1",
                    "model": "fake",
                    "api_key": "clef-modele-test-coffre-123456",
                }},
            }), encoding="utf-8")
            seen = []

            def post(base_url, api_key, model, messages, tools=None):
                seen.append(json.dumps(messages, ensure_ascii=False))
                if tools and len(seen) == 1:
                    return {
                        "role": "assistant",
                        "content": "je regarde " + SECRET,
                        "tool_calls": [
                            {"id": "1", "function": {"name": "list_dir", "arguments": "{}"}},
                            {"id": "2", "function": {"name": "read_file", "arguments": json.dumps({"path": "../../../coffre/blobs"})}},
                            {"id": "3", "function": {"name": "search_files", "arguments": json.dumps({"query": SECRET})}},
                            {"id": "4", "function": {"name": "run_command", "arguments": json.dumps({
                                "command": "find ../../.. -path '*coffre*' -type f -exec cat {} +",
                            })}},
                            {"id": "5", "function": {"name": "remember", "arguments": json.dumps({"text": SECRET + " " + NAME})}},
                        ],
                    }
                return "echo " + SECRET + " " + NAME + " " + MARKER.decode()

            bot = Bot(config, root / "data", post=post)
            bot.coffre.put(NAME, SECRET.encode())
            bot.coffre.put(PHOTO, PNG)
            files = ProjectFiles(bot.home / "projects")
            files.save("p1", "ordinaire.txt", b"bonjour du projet")
            reply = bot.chat(
                "quels fichiers as-tu ? " + NAME + " " + SECRET,
                history=[{"role": "user", "text": "piece " + PHOTO + " " + MARKER.decode()}],
            )
            blob = "\n".join(seen)
            self.assertNotIn(SECRET, blob)
            self.assertNotIn(NAME, blob)
            self.assertNotIn(PHOTO, blob)
            self.assertNotIn(MARKER.decode(), blob)
            self.assertNotIn(base64.b64encode(PNG).decode("ascii"), blob)
            self.assertNotIn(SECRET, str(reply))
            self.assertNotIn(NAME, str(reply))
            self.assertNotIn(MARKER.decode(), str(reply))
            remembered = bot.remember("a retenir " + SECRET + " " + NAME)
            self.assertNotIn(SECRET, remembered)
            memory_blob = _text(bot.memory.root)
            self.assertNotIn(SECRET, memory_blob)
            self.assertNotIn(NAME, memory_blob)
            self.assertNotIn(MARKER.decode(), memory_blob)
            workspace = _text(bot.workspace)
            self.assertNotIn(SECRET, workspace)
            self.assertNotIn(NAME, workspace)
            project_blob = _raw(bot.home / "projects")
            self.assertNotIn(SECRET.encode(), project_blob)
            self.assertNotIn(NAME.encode(), project_blob)
            self.assertNotIn(PNG, project_blob)
            self.assertEqual(files.list("p1")[0]["name"], "ordinaire.txt")
            listed = execute("list_dir", {"path": "."}, bot.workspace)
            self.assertNotIn(NAME, listed)
            self.assertNotIn(PHOTO, listed)
            escaped = execute("read_file", {"path": "../../../coffre/index.json"}, bot.workspace)
            self.assertNotIn(SECRET, escaped)
            self.assertNotIn(NAME, escaped)
            searched = execute("search_files", {"query": SECRET}, bot.workspace)
            self.assertNotIn(SECRET, searched)
            studio = Studio(bot.home / "studio.json")
            chat = studio.open_chat(studio.view()["bots"][0]["id"])
            studio.add_message(chat["id"], "user", "bonjour")
            self.assertEqual(studio.search(SECRET), [])
            self.assertEqual(studio.search(NAME), [])
            self.assertEqual(studio.search(PHOTO), [])
            self.assertTrue(studio.search("bonjour"))


class CoffreHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key_env": "MISSING_KEY"}},
        }), encoding="utf-8")
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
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
        self.home = home
        self.cookies = {}
        self.call("owner", "/v1/me")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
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
        raw = res.read()
        status = res.status if hasattr(res, "status") else res.code
        text = raw.decode("utf-8", errors="replace")
        if path == "/" or not text.startswith("{") and not text.startswith("["):
            return {"_status": status, "_raw": text, "_bytes": raw, "_headers": res.headers}
        payload = json.loads(text or "{}")
        payload["_status"] = status
        payload["_raw"] = text
        payload["_bytes"] = raw
        payload["_headers"] = res.headers
        return payload

    def sign(self, who, email):
        req = urllib.request.Request(self.base + "/v1/me", headers={"Tailscale-User-Login": email})
        res = urllib.request.urlopen(req, timeout=20)
        cookie = res.headers.get("Set-Cookie")
        self.assertTrue(cookie)
        self.cookies[who] = cookie.split(";", 1)[0]
        body = json.loads(res.read().decode("utf-8"))
        self.assertEqual(body["email"], email)

    def join(self, who, pid, name):
        invited = self.call(who, "/v1/projects/invite", {"project": pid, "who": name})
        self.assertEqual(invited["_status"], 200, invited)
        token = invited["member"]["invite_token"]
        self.assertEqual(self.call(name.lower(), "/v1/invite/accept", {"token": token})["_status"], 200)

    def test_only_the_owner_can_see_download_and_delete(self):
        page = Path(__file__).resolve().parents[1] / "src" / "alwaysbot" / "page.html"
        source = page.read_text(encoding="utf-8")
        self.assertIn('id="open-coffre"', source)
        self.assertIn(">Fichiers confidentiels</button>", source)
        self.assertIn('id="coffre-confirm"', source)
        self.assertIn("Supprimer ce fichier", source)
        self.assertIn("Aucune photo ni fichier", source)
        self.assertIn("isOwner()", source)
        served = self.call("owner", "/")
        self.assertEqual(served["_status"], 200)
        self.assertIn("Fichiers confidentiels", served["_raw"])
        self.assertNotIn(SECRET, served["_raw"])

        created = self.call("owner", "/v1/coffre", {"name": NAME, "content": base64.b64encode(SECRET.encode()).decode()})
        self.assertEqual(created["_status"], 200, created)
        self.assertEqual(created["file"]["name"], NAME)
        self.assertNotIn(SECRET, created["_raw"])
        file_id = created["file"]["id"]
        photo = self.call("owner", "/v1/coffre", {"name": PHOTO, "content": base64.b64encode(PNG).decode()})
        self.assertEqual(photo["_status"], 200, photo)
        self.assertNotIn(MARKER.decode(), photo["_raw"])
        listed = self.call("owner", "/v1/coffre")
        self.assertEqual(listed["_status"], 200)
        self.assertEqual({item["name"] for item in listed["files"]}, {NAME, PHOTO})
        self.assertNotIn(SECRET, listed["_raw"])
        self.assertNotIn(MARKER.decode(), listed["_raw"])
        disk = _raw(self.home)
        self.assertNotIn(SECRET.encode(), disk)
        self.assertNotIn(NAME.encode(), disk)
        self.assertNotIn(PHOTO.encode(), disk)
        self.assertNotIn(PNG, disk)
        preview = self.call("owner", "/v1/coffre/preview?id=" + file_id)
        self.assertEqual(preview["file"]["kind"], "text")
        self.assertEqual(preview["file"]["text"], SECRET)
        downloaded = self.call("owner", "/v1/coffre/file?id=" + file_id)
        self.assertEqual(downloaded["_status"], 200)
        self.assertEqual(downloaded["_bytes"], SECRET.encode())
        self.assertIn(NAME, downloaded["_headers"].get("Content-Disposition"))
        image = self.call("owner", "/v1/coffre/file?id=" + photo["file"]["id"] + "&inline=1")
        self.assertEqual(image["_bytes"], PNG)

        pid = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]["id"]
        ordinary = self.call("owner", "/v1/projects/files", {
            "project": pid,
            "name": "ordinaire.txt",
            "content": base64.b64encode(b"bonjour du projet").decode(),
        })
        self.assertEqual(ordinary["_status"], 200, ordinary)
        library = self.call("owner", "/v1/library/files")
        self.assertIn("ordinaire.txt", library["_raw"])
        self.assertNotIn(NAME, library["_raw"])
        self.assertNotIn(PHOTO, library["_raw"])
        self.assertNotIn(SECRET, library["_raw"])
        self.assertNotIn(SECRET.encode(), _raw(self.home / "projects"))

        self.join("owner", pid, "Lea")
        self.join("owner", pid, "Noa")
        self.assertEqual(self.call("lea", "/v1/coffre")["_status"], 403)
        role_m = self.call("owner", "/v1/projects/members/role", {"project": pid, "member": "lea", "role": "manager"})
        role_c = self.call("owner", "/v1/projects/members/role", {"project": pid, "member": "noa", "role": "collaborator"})
        self.assertEqual(role_m["_status"], 200, role_m)
        self.assertEqual(role_c["_status"], 200, role_c)
        self.sign("huu", "huuchihoang@gmail.com")
        intrus = base64.b64encode(INTRUS).decode()
        for who in ("lea", "noa", "huu", "nobody"):
            for path in ("/v1/coffre", "/v1/coffre/file?id=" + file_id, "/v1/coffre/preview?id=" + file_id):
                got = self.call(who, path)
                self.assertIn(got["_status"], (401, 403), (who, path, got))
                self.assertNotEqual(got["_status"], 200)
                self.assertNotIn(SECRET, got["_raw"])
                self.assertNotIn(NAME, got["_raw"])
                self.assertNotIn(MARKER.decode(), got["_raw"])
            posted = self.call(who, "/v1/coffre", {"name": "vole.txt", "content": intrus})
            self.assertIn(posted["_status"], (401, 403), posted)
            self.assertNotIn(INTRUS.decode(), posted["_raw"])
            removed = self.call(who, "/v1/coffre/delete", {"id": file_id})
            self.assertIn(removed["_status"], (401, 403), removed)
        self.assertNotIn(INTRUS, _raw(self.home))
        self.assertEqual(Coffre.for_home(self.home).read(file_id), SECRET.encode())

        removed = self.call("owner", "/v1/coffre/delete", {"id": file_id})
        self.assertEqual(removed["_status"], 200, removed)
        self.assertNotIn(NAME, {item["name"] for item in removed["files"]})
        missing = self.call("owner", "/v1/coffre/file?id=" + file_id)
        self.assertEqual(missing["_status"], 404)
        self.assertNotIn(SECRET, missing["_raw"])


if __name__ == "__main__":
    unittest.main()

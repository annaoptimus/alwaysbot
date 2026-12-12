import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.project_files import ProjectFiles, clean_name
from alwaysbot.studio import Studio


class ProjectFilesTests(unittest.TestCase):
    def test_save_list_preview_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = ProjectFiles(Path(tmp) / "projects")
            saved = files.save("p1", "notes.md", "Bonjour é".encode("utf-8"))
            self.assertEqual(saved["name"], "notes.md")
            again = files.save("p1", "notes.md", b"deux")
            self.assertEqual(again["name"], "notes (2).md")
            names = [item["name"] for item in files.list("p1")]
            self.assertEqual(sorted(names), ["notes (2).md", "notes.md"])
            preview = files.preview("p1", "notes.md")
            self.assertEqual(preview["kind"], "text")
            self.assertEqual(preview["text"], "Bonjour é")
            files.save("p1", "archive.zip", b"PK\x03\x04")
            self.assertEqual(files.preview("p1", "archive.zip")["kind"], "other")
            files.delete("p1", "notes.md")
            self.assertNotIn("notes.md", [item["name"] for item in files.list("p1")])
            self.assertEqual(files.list("p2"), [])

    def test_names_cannot_leave_the_project(self):
        self.assertEqual(clean_name("../../secret.txt"), "secret.txt")
        self.assertEqual(clean_name("/etc/passwd"), "passwd")
        self.assertEqual(clean_name(".env"), "env")
        with self.assertRaises(ValueError):
            clean_name("..")
        with tempfile.TemporaryDirectory() as tmp:
            files = ProjectFiles(Path(tmp) / "projects")
            files.save("p1", "../evil.txt", b"x")
            self.assertTrue((Path(tmp) / "projects" / "p1" / "files" / "evil.txt").exists())
            self.assertFalse((Path(tmp) / "evil.txt").exists())
            with self.assertRaises(LookupError):
                files.path("../p1", "evil.txt")

    def test_too_big_and_bad_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = ProjectFiles(Path(tmp))
            with self.assertRaises(ValueError):
                files.save("p1", "gros.bin", b"x" * (10 * 1024 * 1024 + 1))
            with self.assertRaises(ValueError):
                files.save_base64("p1", "a.txt", "pas du base64 !!")
            saved = files.save_base64("p1", "a.txt", base64.b64encode(b"ok").decode())
            self.assertEqual(saved["size"], 2)


class ProjectFilesHttpTests(unittest.TestCase):
    def test_routes(self):
        import argparse
        import alwaysbot.__main__ as main_module

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = home / "config.json"
            config.write_text(json.dumps({"name": "AlwaysBot"}), encoding="utf-8")
            args = argparse.Namespace(config=str(config), home=str(home))
            bot = main_module._bot(args)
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
            server = original(("127.0.0.1", 0), captured["handler"])
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:%d" % server.server_address[1]
            cookie = {"value": ""}

            def call(path, body=None, raw=False):
                data = json.dumps(body).encode() if body is not None else None
                req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json", "Cookie": cookie["value"]})
                try:
                    res = urllib.request.urlopen(req)
                except urllib.error.HTTPError as exc:
                    res = exc
                got = res.headers.get("Set-Cookie")
                if got:
                    cookie["value"] = got.split(";")[0]
                payload = res.read()
                return res.status, dict(res.headers), payload if raw else json.loads(payload or b"{}")

            try:
                call("/v1/me")
                studio = Studio(home / "studio.json")
                project = studio.add_project("Cabinet")
                pid = project["id"]
                status, _, data = call("/v1/projects/files", {"project": pid, "name": "devis.txt", "content": base64.b64encode("Devis 120 €".encode()).decode()})
                self.assertEqual(status, 200, data)
                self.assertEqual(data["file"]["name"], "devis.txt")
                status, _, data = call("/v1/library/files")
                entry = next(item for item in data["projects"] if item["id"] == pid)
                self.assertEqual([f["name"] for f in entry["files"]], ["devis.txt"])
                status, _, data = call("/v1/projects/files/preview?project=%s&name=devis.txt" % pid)
                self.assertEqual(data["file"]["text"], "Devis 120 €")
                status, headers, payload = call("/v1/projects/files/download?project=%s&name=devis.txt" % pid, raw=True)
                self.assertEqual(status, 200)
                self.assertEqual(payload.decode(), "Devis 120 €")
                self.assertIn("attachment", headers.get("Content-Disposition", ""))
                status, _, data = call("/v1/projects/files", {"project": "p999", "name": "x.txt", "content": ""})
                self.assertEqual(status, 404)
                status, _, data = call("/v1/projects/files/delete", {"project": pid, "name": "devis.txt"})
                self.assertEqual(status, 200)
                status, _, data = call("/v1/projects/files?project=%s" % pid)
                self.assertEqual(data["files"], [])
                status, _, data = call("/v1/projects/files/preview?project=%s&name=devis.txt" % pid)
                self.assertEqual(status, 404)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()

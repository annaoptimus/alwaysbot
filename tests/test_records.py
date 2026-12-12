"""Connect an account and retrieve invoices, orders or reservations.

Secrets stay in the vault. A failed service adds nothing. Gmail and the supplier
are local doubles here: the test does not pretend a real account answered.
"""

import argparse
import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.backup import backup
from alwaysbot.bot import Bot
from alwaysbot.coffre import Coffre
from alwaysbot.connectors import Connectors
from alwaysbot.erasure import apply, inspect
from alwaysbot.project_files import ProjectFiles
from alwaysbot.records import Records, classify
from alwaysbot.studio import Studio
from alwaysbot.vault import MASK, Vault

SECRET = "jeton-fournisseur-9911-ABCDEF"
GMAIL_TOKEN = "gmail-access-9911-ABCDEFGH"
GMAIL_REFRESH = "gmail-refresh-9911-ABCDEFGH"
NEW_TOKEN = "gmail-access-9911-RENOUVELE"
PDF = b"%PDF-1.4\nFACTURE-PDF-9911-XYZ\n"
COFFRE_BODY = "coffre-facture-9911-CORPS"
SERVICE = "https://fournisseur.example/pieces"


def _raw(root: Path) -> bytes:
    blob = bytearray()
    if not root.exists():
        return b""
    for path in sorted(root.rglob("*")):
        if path.is_file():
            blob.extend(path.read_bytes())
            blob.extend(b"\n")
    return bytes(blob)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def allow(url, resolve=None):
    text = str(url or "").strip()
    if "://" not in text:
        text = "https://" + text
    parts = urllib.parse.urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or not host:
        raise ValueError("Cette adresse n'est pas valable.")
    if host in {"127.0.0.1", "localhost", "0.0.0.0"} or host.endswith(".local"):
        raise ValueError("Cette adresse est interne ou privée : refusée.")
    return text


def _gmail_message():
    return {
        "id": "m1",
        "snippet": "Facture 120,00 EUR",
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [
                {"name": "Subject", "value": "Facture F-14"},
                {"name": "From", "value": "Papeterie <factures@papeterie.test>"},
                {"name": "Date", "value": "15 Jan 2026"},
            ],
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64url("Merci pour votre facture.".encode())}},
                {
                    "mimeType": "application/pdf",
                    "filename": "facture-f14.pdf",
                    "body": {"attachmentId": "att1", "size": len(PDF)},
                },
            ],
        },
    }


class Net:
    def __init__(self, gmail_status=200, service_status=200, service_body=None, refresh=False):
        self.calls = []
        self.gmail_status = gmail_status
        self.service_status = service_status
        self.service_body = service_body
        self.refresh = refresh
        self.gmail_tries = 0

    def __call__(self, method, url, headers, body=None):
        self.calls.append((method, url, dict(headers or {}), body))
        path = urllib.parse.urlsplit(url).path.rstrip("/")
        if "oauth2.googleapis.com/token" in url:
            if not self.refresh:
                return 400, b'{"error":"invalid_grant"}'
            return 200, json.dumps({"access_token": NEW_TOKEN}).encode()
        if "gmail.googleapis.com" in url and "/attachments/" in path:
            return 200, json.dumps({"data": _b64url(PDF), "size": len(PDF)}).encode()
        if "gmail.googleapis.com" in url and path.endswith("/messages"):
            self.gmail_tries += 1
            if self.refresh and self.gmail_tries == 1:
                return 401, b'{"error":{"message":"expired"}}'
            if self.gmail_status != 200:
                return self.gmail_status, b'{"error":{"message":"nope"}}'
            return 200, json.dumps({"messages": [{"id": "m1"}]}).encode()
        if "gmail.googleapis.com" in url:
            if self.gmail_status != 200 and not self.refresh:
                return self.gmail_status, b"{}"
            return 200, json.dumps(_gmail_message()).encode()
        if self.service_body is None:
            return self.service_status, b"not-json"
        return self.service_status, self.service_body


def _box(root: Path, net=None, check=allow):
    home = root
    vault = Vault.for_home(home)
    files = ProjectFiles(home / "projects")
    coffre = Coffre.for_home(home)
    records = Records(
        home,
        vault,
        Connectors(home / "connectors.json"),
        files,
        coffre,
        http=net or Net(),
        check_url=check,
        google_app=lambda: ("client-id", "client-secret-9911"),
    )
    return records, vault, files, coffre


class ClassifyTests(unittest.TestCase):
    def test_words(self):
        self.assertEqual(classify("Facture F-14"), "invoice")
        self.assertEqual(classify("Votre réservation est confirmée"), "reservation")
        self.assertEqual(classify("Commande C-9"), "order")
        self.assertEqual(classify("border collie"), "")
        self.assertEqual(classify("Réunion mardi"), "")


class RecordStoreTests(unittest.TestCase):
    def test_secret_stays_in_the_vault_and_connect_does_not_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            net = Net()
            records, vault, _files, _coffre = _box(root, net)
            saved = records.connect_account("Papeterie", SERVICE, SECRET, project_id="p1")
            self.assertTrue(saved["ok"])
            self.assertIn("coffre", saved["note"].lower())
            self.assertEqual(net.calls, [])
            self.assertEqual(vault.get("records:c1:secret"), SECRET)
            listed = json.dumps(records.view())
            self.assertNotIn(SECRET, listed)
            self.assertNotIn(SECRET, (root / "records.json").read_text(encoding="utf-8"))
            self.assertNotIn(SECRET.encode(), _raw(root))
            self.assertTrue(saved["account"]["connected"])
            self.assertEqual(saved["account"]["status"], "connected")

    def test_private_address_and_short_secret_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records, vault, _files, _coffre = _box(root, Net(), check=None)
            with self.assertRaises(ValueError):
                records.connect_account("Local", "http://127.0.0.1:9/pieces", SECRET, project_id="p1")
            with self.assertRaises(ValueError):
                records.connect_account("Court", SERVICE, "court", project_id="p1")
            self.assertFalse((root / "records.json").exists())
            self.assertEqual(vault.names(), [])
            self.assertNotIn(SECRET.encode(), _raw(root))

    def test_gmail_not_connected_adds_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            net = Net()
            records, _vault, files, _coffre = _box(root, net)
            result = records.pull_gmail("p1", False)
            self.assertFalse(result["ok"])
            self.assertIn("n'est pas connecté", result["error"])
            self.assertEqual(result["added"], [])
            self.assertEqual(net.calls, [])
            self.assertEqual(files.list("p1"), [])
            self.assertIn("pas connecté", records.view()["gmail"]["error"])

    def test_gmail_double_saves_the_invoice_and_not_the_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            net = Net()
            records, _vault, files, _coffre = _box(root, net)
            records.connectors.save("gmail", {"email": "factures@example.com", "access_token": GMAIL_TOKEN, "refresh_token": GMAIL_REFRESH})
            noise = dict(_gmail_message())
            noise["id"] = "m2"
            noise["snippet"] = "Réunion mardi"
            noise["payload"] = {
                "mimeType": "text/plain",
                "headers": [{"name": "Subject", "value": "Réunion mardi"}],
                "body": {"data": _b64url("On se voit mardi.".encode())},
            }

            def http(method, url, headers, body=None):
                path = urllib.parse.urlsplit(url).path.rstrip("/")
                if path.endswith("/messages"):
                    net.calls.append((method, url, headers, body))
                    return 200, json.dumps({"messages": [{"id": "m2"}, {"id": "m1"}]}).encode()
                if path.endswith("/m2"):
                    return 200, json.dumps(noise).encode()
                return net(method, url, headers, body)

            records.http = http
            result = records.pull_gmail("p1", False)
            self.assertTrue(result["ok"], result)
            self.assertEqual(len(result["added"]), 1)
            self.assertEqual(result["added"][0]["kind"], "invoice")
            self.assertEqual(result["added"][0]["party"], "Papeterie")
            names = [item["name"] for item in files.list("p1")]
            self.assertIn("facture-f14.pdf", names)
            self.assertEqual(files.path("p1", "facture-f14.pdf").read_bytes(), PDF)
            opened = records.open_item(result["added"][0]["id"])
            self.assertEqual(opened["file"]["kind"], "pdf")
            disk = _raw(root)
            self.assertNotIn(GMAIL_TOKEN.encode(), disk)
            self.assertNotIn(GMAIL_REFRESH.encode(), disk)
            self.assertNotIn(GMAIL_TOKEN, json.dumps(records.view()))
            again = records.pull_gmail("p1", False)
            self.assertEqual(again["added"], [])
            self.assertIn("déjà", again["note"])

    def test_expired_gmail_token_is_refreshed_into_the_vault(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            net = Net(refresh=True)
            records, vault, _files, _coffre = _box(root, net)
            records.connectors.save("gmail", {"email": "factures@example.com", "access_token": GMAIL_TOKEN, "refresh_token": GMAIL_REFRESH})
            result = records.pull_gmail("p1", False)
            self.assertTrue(result["ok"], result)
            self.assertEqual(len(result["added"]), 1)
            self.assertEqual(records.connectors.fields("gmail")["access_token"], NEW_TOKEN)
            disk = _raw(root)
            self.assertNotIn(NEW_TOKEN.encode(), disk)
            self.assertNotIn(GMAIL_TOKEN.encode(), disk)
            self.assertNotIn("client-secret-9911".encode(), disk)
            self.assertTrue(vault.has("connector:gmail:access_token"))

    def test_gmail_error_adds_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            net = Net(gmail_status=500)
            records, _vault, files, _coffre = _box(root, net)
            records.connectors.save("gmail", {"email": "factures@example.com", "access_token": GMAIL_TOKEN})
            result = records.pull_gmail("p1", False)
            self.assertFalse(result["ok"])
            self.assertIn("500", result["error"])
            self.assertEqual(result["added"], [])
            self.assertEqual(files.list("p1"), [])

    def test_service_refusal_adds_nothing_and_a_real_list_is_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = json.dumps({"items": [{
                "kind": "order",
                "title": "Commande papier",
                "ref": "C-9",
                "date": "2026-02-01",
                "amount": "40.00",
                "currency": "EUR",
                "party": "Papeterie",
                "filename": "commande-c9.txt",
                "text": "2 ramettes. code " + SECRET,
            }]}).encode()
            net = Net(service_status=403, service_body=b'{"error":"interdit"}')
            records, vault, files, _coffre = _box(root, net)
            records.connect_account("Papeterie", SERVICE, SECRET, project_id="p1")
            refused = records.pull_account("c1")
            self.assertFalse(refused["ok"])
            self.assertIn("Aucune pièce", refused["error"])
            self.assertEqual(refused["added"], [])
            self.assertEqual(files.list("p1"), [])
            self.assertNotIn(SECRET, refused["error"])
            net.service_status = 200
            net.service_body = body
            pulled = records.pull_account("c1")
            self.assertTrue(pulled["ok"], pulled)
            self.assertEqual(pulled["added"][0]["kind"], "order")
            self.assertEqual(pulled["added"][0]["ref"], "C-9")
            text = files.path("p1", "commande-c9.txt").read_text(encoding="utf-8")
            self.assertIn("2 ramettes", text)
            self.assertNotIn(SECRET, text)
            self.assertIn(MASK, text)
            opened = records.open_item(pulled["added"][0]["id"])
            self.assertEqual(opened["file"]["kind"], "text")
            self.assertIn("40.00", opened["file"]["text"])
            self.assertNotIn(SECRET, json.dumps(records.view()))
            self.assertNotIn(SECRET.encode(), _raw(root))
            vault.delete("records:c1:secret")
            before = len(net.calls)
            missing = records.pull_account("c1")
            self.assertFalse(missing["ok"])
            self.assertIn("Non connecté", missing["error"])
            self.assertEqual(len(net.calls), before)

    def test_import_library_and_confidential_coffre(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records, _vault, files, coffre = _box(root, Net())
            plain = records.import_file("invoice", "devis.txt", base64.b64encode(b"Devis 120 EUR").decode(), project_id="p1", title="Devis", ref="D-1", amount="120.00", currency="EUR")
            self.assertEqual(plain["item"]["kind_label"], "Facture")
            self.assertEqual(files.path("p1", "devis.txt").read_text(encoding="utf-8"), "Devis 120 EUR")
            hidden = records.import_file(
                "reservation",
                "contrat-coffre-9911.txt",
                base64.b64encode(COFFRE_BODY.encode()).decode(),
                confidential=True,
                title="Séjour",
            )
            self.assertTrue(hidden["item"]["confidential"])
            self.assertEqual(hidden["item"]["title"], "contrat-coffre-9911.txt")
            index = (root / "records.json").read_text(encoding="utf-8")
            self.assertNotIn("contrat-coffre-9911", index)
            self.assertNotIn(COFFRE_BODY, index)
            self.assertNotIn(COFFRE_BODY.encode(), _raw(root))
            opened = records.open_item(hidden["item"]["id"])
            self.assertEqual(opened["file"]["text"], COFFRE_BODY)
            self.assertEqual(coffre.read(opened["file"]["id"]), COFFRE_BODY.encode())
            records.remove_item(plain["item"]["id"])
            self.assertEqual(files.list("p1"), [])
            self.assertEqual(records.view()["items"][0]["id"], hidden["item"]["id"])

    def test_backup_and_prompt_do_not_carry_the_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "data"
            home.mkdir()
            config = home / "config.json"
            config.write_text(json.dumps({"name": "AlwaysBot"}), encoding="utf-8")
            bot = Bot(config, home)
            net = Net()
            records = Records(
                home, bot.vault, Connectors(home / "connectors.json"), ProjectFiles(home / "projects"), bot.coffre,
                http=net, check_url=allow, google_app=lambda: ("client-id", "client-secret-9911"),
            )
            records.connect_account("Papeterie", SERVICE, SECRET, project_id="p1")
            records.import_file("invoice", "contrat-coffre-9911.txt", base64.b64encode(COFFRE_BODY.encode()).decode(), confidential=True)
            sealed = bot._seal("le jeton est " + SECRET)
            self.assertNotIn(SECRET, sealed)
            self.assertIn(MASK, sealed)
            dest = root / "backups"
            made = backup(home, dest, kind="manual")
            copied = _raw(made)
            self.assertNotIn(SECRET.encode(), copied)
            self.assertNotIn(COFFRE_BODY.encode(), copied)
            self.assertNotIn(b"contrat-coffre-9911", copied)
            journal = home / "journal.json"
            if journal.exists():
                self.assertNotIn(SECRET, journal.read_text(encoding="utf-8"))

    def test_a_planted_password_is_moved_out_of_the_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            planted = {"v": 1, "seq": 1, "accounts": [{"id": "c9", "name": "X", "password": SECRET, "base_url": SERVICE}], "items": []}
            (root / "records.json").write_text(json.dumps(planted), encoding="utf-8")
            records, vault, _files, _coffre = _box(root, Net())
            records.view()
            text = (root / "records.json").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, text)
            self.assertNotIn("password", text)
            self.assertEqual(vault.get("records:c9:secret"), SECRET)

    def test_erasure_keeps_the_amount_and_drops_the_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records, _vault, _files, _coffre = _box(root, Net())
            records.import_file(
                "invoice", "note.txt", base64.b64encode(b"Facture").decode(),
                project_id="p1", title="Facture de Luan", party="Luan", ref="F-1", amount="15.50", currency="EUR",
            )
            person = {"id": "luan", "names": ["Luan"]}
            counted = inspect(root, person, 7, 1_700_000_000)
            self.assertGreaterEqual(counted["mentions"], 1)
            apply(root, person, 7, 1_700_000_000)
            text = (root / "records.json").read_text(encoding="utf-8")
            self.assertNotIn("Luan", text)
            self.assertIn("15.50", text)
            self.assertIn("F-1", text)

    def test_disconnect_removes_the_vault_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records, vault, _files, _coffre = _box(root, Net())
            records.connect_account("Papeterie", SERVICE, SECRET, project_id="p1")
            records.disconnect_account("c1")
            self.assertFalse(vault.has("records:c1:secret"))
            self.assertEqual(records.view()["accounts"], [])


class RecordHttpTests(unittest.TestCase):
    def test_routes_buttons_and_guest(self):
        import alwaysbot.__main__ as main_module
        import alwaysbot.records as records_module

        calls = []

        def http(method, url, headers, body=None):
            calls.append(url)
            path = urllib.parse.urlsplit(url).path.rstrip("/")
            if "gmail.googleapis.com" in url and path.endswith("/messages"):
                return 200, json.dumps({"messages": [{"id": "m1"}]}).encode()
            if "gmail.googleapis.com" in url and "/attachments/" in path:
                return 200, json.dumps({"data": _b64url(PDF), "size": len(PDF)}).encode()
            if "gmail.googleapis.com" in url:
                return 200, json.dumps(_gmail_message()).encode()
            if url.startswith(SERVICE):
                payload = {"items": [{
                    "kind": "order", "title": "Commande papier", "ref": "C-9", "date": "2026-02-01",
                    "amount": "40.00", "currency": "EUR", "party": "Papeterie",
                    "filename": "commande-http.txt", "text": "2 ramettes",
                }]}
                return 200, json.dumps(payload).encode()
            return 404, b"{}"

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = home / "config.json"
            config.write_text(json.dumps({"name": "AlwaysBot"}), encoding="utf-8")
            bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
            captured = {}
            original = ThreadingHTTPServer
            original_http = records_module.default_http
            original_check = records_module.ensure_public
            records_module.default_http = http
            records_module.ensure_public = allow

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
                records_module.default_http = original_http
                records_module.ensure_public = original_check
            server = original(("127.0.0.1", 0), captured["handler"])
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:%d" % server.server_address[1]
            cookies = {}

            def call(who, path, body=None, raw=False):
                data = json.dumps(body).encode() if body is not None else None
                req = urllib.request.Request(
                    base + path, data=data,
                    headers={"Content-Type": "application/json", "Cookie": cookies.get(who, "")},
                )
                try:
                    res = urllib.request.urlopen(req, timeout=20)
                except urllib.error.HTTPError as exc:
                    res = exc
                got = res.headers.get("Set-Cookie")
                if got:
                    cookies[who] = got.split(";", 1)[0]
                payload = res.read()
                status = res.status if hasattr(res, "status") else res.code
                if raw:
                    return status, payload
                return status, json.loads(payload or b"{}")

            try:
                self.assertEqual(call("owner", "/v1/me")[0], 200)
                status, data = call("owner", "/v1/records")
                self.assertEqual(status, 200)
                self.assertFalse(data["gmail"]["connected"])
                self.assertEqual(data["items"], [])
                project = call("owner", "/v1/projects", {"name": "Cabinet"})[1]["project"]["id"]
                status, data = call("owner", "/v1/records/gmail", {"project": project})
                self.assertEqual(status, 200)
                self.assertFalse(data["ok"])
                self.assertIn("n'est pas connecté", data["error"])
                self.assertEqual(calls, [])
                Connectors(home / "connectors.json").save("gmail", {
                    "email": "factures@example.com", "access_token": GMAIL_TOKEN, "refresh_token": GMAIL_REFRESH,
                })
                status, data = call("owner", "/v1/records/gmail", {"project": project})
                self.assertEqual(status, 200, data)
                self.assertTrue(data["ok"], data)
                self.assertEqual(data["added"][0]["kind"], "invoice")
                item_id = data["added"][0]["id"]
                self.assertNotIn(GMAIL_TOKEN, json.dumps(data))
                status, opened = call("owner", "/v1/records/open?id=" + item_id)
                self.assertEqual(status, 200)
                self.assertEqual(opened["file"]["kind"], "pdf")
                status, payload = call("owner", "/v1/records/file?id=" + item_id, raw=True)
                self.assertEqual(status, 200)
                self.assertEqual(payload, PDF)
                status, refused = call("owner", "/v1/records/account", {
                    "name": "Local", "url": "http://127.0.0.1/pieces", "secret": SECRET, "project": project,
                })
                self.assertEqual(status, 400)
                self.assertIn("priv", refused["error"])
                status, saved = call("owner", "/v1/records/account", {
                    "name": "Papeterie", "url": SERVICE, "secret": SECRET, "project": project, "auth": "bearer",
                })
                self.assertEqual(status, 200, saved)
                self.assertNotIn(SECRET, json.dumps(saved))
                self.assertTrue(saved["account"]["connected"])
                self.assertIn("coffre", saved["note"])
                account_id = saved["account"]["id"]
                status, pulled = call("owner", "/v1/records/pull", {"id": account_id})
                self.assertEqual(status, 200, pulled)
                self.assertTrue(pulled["ok"], pulled)
                self.assertEqual(pulled["added"][0]["ref"], "C-9")
                status, imported = call("owner", "/v1/records/import", {
                    "kind": "invoice", "name": "devis.txt", "project": project,
                    "content": base64.b64encode("Devis 120 EUR".encode()).decode(),
                })
                self.assertEqual(status, 200, imported)
                library = call("owner", "/v1/library/files")[1]
                names = [item["name"] for block in library["projects"] if block["id"] == project for item in block["files"]]
                self.assertIn("devis.txt", names)
                self.assertIn("facture-f14.pdf", names)
                status, hidden = call("owner", "/v1/records/import", {
                    "kind": "reservation", "name": "contrat-coffre-9911.txt", "confidential": True,
                    "content": base64.b64encode(COFFRE_BODY.encode()).decode(),
                })
                self.assertEqual(status, 200, hidden)
                self.assertTrue(hidden["item"]["confidential"])
                disk = _raw(home)
                self.assertNotIn(SECRET.encode(), disk)
                self.assertNotIn(GMAIL_TOKEN.encode(), disk)
                self.assertNotIn(COFFRE_BODY.encode(), disk)
                self.assertNotIn(b"contrat-coffre-9911", (home / "records.json").read_bytes())
                status, opened = call("owner", "/v1/records/open?id=" + hidden["item"]["id"])
                self.assertEqual(opened["file"]["text"], COFFRE_BODY)
                invited = call("owner", "/v1/projects/invite", {"project": project, "who": "Nora"})[1]
                self.assertEqual(call("nora", "/v1/invite/accept", {"token": invited["member"]["invite_token"]})[0], 200)
                self.assertEqual(call("nora", "/v1/records")[0], 403)
                self.assertEqual(call("nora", "/v1/records/import", {"kind": "invoice", "name": "x.txt", "content": base64.b64encode(b"x").decode(), "project": project})[0], 403)
                self.assertEqual(call("owner", "/v1/records/remove", {"id": item_id})[0], 200)
                self.assertEqual(call("owner", "/v1/records/account/remove", {"id": account_id})[0], 200)
                self.assertFalse(Vault.for_home(home).has("records:" + account_id + ":secret"))
            finally:
                server.shutdown()
                server.server_close()

    def test_page_has_working_controls(self):
        page = Path(__file__).resolve().parents[1] / "src" / "alwaysbot" / "page.html"
        source = page.read_text(encoding="utf-8")
        for marker in (
            'id="open-records"',
            "Récupérer dans Gmail",
            "Connecter Gmail",
            "Enregistrer le compte",
            "Récupérer",
            "Retirer le compte",
            "Choisir un fichier",
            "Importer",
            "Télécharger",
            "pieces-gmail-pull",
            "pieces-account-save",
            "/v1/records/import",
            "/v1/records/pull",
            "/v1/connectors/gmail/start",
        ):
            self.assertIn(marker, source, marker)

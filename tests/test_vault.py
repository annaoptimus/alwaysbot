"""Vault: secrets stay encrypted, out of prompts, logs, and plaintext backups."""

import argparse
import contextlib
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from alwaysbot.backup import backup
from alwaysbot.bot import Bot
from alwaysbot.connectors import Connectors
from alwaysbot.provider import ProviderError
from alwaysbot.vault import MASK, Vault, _b64d, _b64e, absorb_env, mask_text

SECRET = "clef-test-alwaysbot-9999-abcdef"
SECRET_B = "clef-test-alwaysbot-8888-ghijkl"


def _files(root: Path) -> str:
    parts = []
    if not root.exists():
        return ""
    for path in root.rglob("*"):
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(parts)


class VaultStoreTests(unittest.TestCase):
    def test_disk_holds_ciphertext_and_the_key_is_not_beside_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "data"
            vault = Vault(home)
            vault.put("MINIMAX_API_KEY", SECRET)
            raw = (home / "vault.json").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, raw)
            self.assertNotIn(SECRET.encode(), (home / "vault.json").read_bytes())
            self.assertEqual((home / "vault.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(vault.get("MINIMAX_API_KEY"), SECRET)
            self.assertEqual(Vault(home).get("MINIMAX_API_KEY"), SECRET)
            self.assertEqual(vault.public_list(), [{"name": "MINIMAX_API_KEY"}])
            self.assertNotIn("value", vault.public_list()[0])
            machine = Path("/etc/machine-id").read_text(encoding="utf-8").strip()
            self.assertNotIn(machine, raw)
            self.assertFalse(any(path.name.endswith(".key") for path in home.rglob("*")))
            self.assertIsNone(vault.key_path)

    def test_replace_delete_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Vault(Path(tmp) / "data")
            vault.put("GITHUB_TOKEN", SECRET)
            vault.put("GITHUB_TOKEN", SECRET_B)
            self.assertEqual(vault.names(), ["GITHUB_TOKEN"])
            self.assertEqual(vault.get("GITHUB_TOKEN"), SECRET_B)
            data = json.loads(vault.store_path.read_text(encoding="utf-8"))
            cipher = bytearray(_b64d(data["secrets"]["GITHUB_TOKEN"]["c"]))
            cipher[0] ^= 0x01
            data["secrets"]["GITHUB_TOKEN"]["c"] = _b64e(bytes(cipher))
            vault.store_path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(vault.get("GITHUB_TOKEN"), "")
            self.assertTrue(vault.delete("GITHUB_TOKEN"))
            self.assertFalse(vault.delete("GITHUB_TOKEN"))
            self.assertEqual(vault.names(), [])

    def test_fallback_key_file_is_outside_the_data_and_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "data"

            def key_file(home_path):
                return root / "cles" / "vault.key"

            with patch("alwaysbot.vault.machine_material", return_value=b""), patch("alwaysbot.vault.key_file_for", key_file):
                vault = Vault(home)
                vault.put("SLACK_CLIENT_SECRET", SECRET)
                self.assertTrue(vault.key_path.is_file())
                self.assertEqual(vault.key_path.stat().st_mode & 0o777, 0o600)
                self.assertFalse(str(vault.key_path.resolve()).startswith(str(home.resolve())))
                self.assertNotIn(SECRET.encode(), vault.key_path.read_bytes())
                self.assertNotIn(SECRET, (home / "vault.json").read_text(encoding="utf-8"))
                self.assertEqual(vault.get("SLACK_CLIENT_SECRET"), SECRET)

    def test_mask_ignores_very_short_values(self):
        self.assertEqual(mask_text("la lettre k reste", ["k"]), "la lettre k reste")
        self.assertEqual(mask_text("voici " + SECRET, [SECRET]), "voici " + MASK)

    def test_env_file_moves_into_the_vault_and_keeps_other_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = root / ".env"
            env.write_text(
                'MINIMAX_API_KEY="' + SECRET + '"\nGOOGLE_CLIENT_ID=public-id\nPORT=8787\n',
                encoding="utf-8",
            )
            vault = Vault(root / "data")
            moved = absorb_env(env, vault)
            self.assertEqual(moved, ["MINIMAX_API_KEY"])
            text = env.read_text(encoding="utf-8")
            self.assertNotIn(SECRET, text)
            self.assertIn("public-id", text)
            self.assertIn("8787", text)
            self.assertIn("coffre", text)
            self.assertEqual(vault.get("MINIMAX_API_KEY"), SECRET)
            env.write_text("MINIMAX_API_KEY=" + SECRET_B + "\n", encoding="utf-8")
            absorb_env(env, vault)
            self.assertEqual(vault.get("MINIMAX_API_KEY"), SECRET)
            self.assertNotIn(SECRET_B, env.read_text(encoding="utf-8"))

    def test_model_config_migrates_without_losing_the_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.json"
            config.write_text(json.dumps({
                "name": "anna",
                "instructions": "Consigne " + SECRET,
                "routing": {
                    "default": {
                        "base_url": "https://api.minimax.io/v1",
                        "model": "MiniMax-M3.1-Flash",
                        "api_key": SECRET,
                    },
                    "fallback": [{
                        "base_url": "https://api.deepseek.com/v1",
                        "model": "deepseek-chat",
                        "api_key_env": "DEEPSEEK_API_KEY",
                        "api_key": SECRET_B,
                    }],
                },
            }), encoding="utf-8")
            seen = {}

            def post(base_url, api_key, model, messages, tools=None):
                seen["key"] = api_key
                seen["model"] = model
                seen["messages"] = json.dumps(messages, ensure_ascii=False)
                return "ok"

            bot = Bot(config, root / "data", post=post)
            stored = config.read_text(encoding="utf-8")
            self.assertNotIn(SECRET, stored)
            self.assertNotIn(SECRET_B, stored)
            self.assertIn("MiniMax-M3.1-Flash", stored)
            self.assertIn("deepseek-chat", stored)
            self.assertIn("https://api.minimax.io/v1", stored)
            self.assertIn("https://api.deepseek.com/v1", stored)
            self.assertEqual(bot.vault.get("MINIMAX_API_KEY"), SECRET)
            self.assertEqual(bot.vault.get("DEEPSEEK_API_KEY"), SECRET_B)
            self.assertNotIn(SECRET, (bot.memory.root / "system.md").read_text(encoding="utf-8"))
            self.assertEqual(bot.chat("bonjour"), "ok")
            self.assertEqual(seen["key"], SECRET)
            self.assertEqual(seen["model"], "MiniMax-M3.1-Flash")
            self.assertNotIn(SECRET, seen["messages"])

    def test_connector_tokens_leave_the_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path = home / "connectors.json"
            path.write_text(json.dumps({
                "github": {"token": SECRET, "login": "anna"},
                "gmail": {"email": "a@b.c", "refresh_token": SECRET_B},
            }), encoding="utf-8")
            box = Connectors(path)
            self.assertEqual(box.fields("github")["token"], SECRET)
            self.assertEqual(box.fields("github")["login"], "anna")
            self.assertEqual(box.fields("gmail")["refresh_token"], SECRET_B)
            self.assertEqual(box.fields("gmail")["email"], "a@b.c")
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn(SECRET, raw)
            self.assertNotIn(SECRET_B, raw)
            listed = str(box.catalog())
            self.assertNotIn(SECRET, listed)
            self.assertNotIn(SECRET_B, listed)
            self.assertTrue(next(item for item in box.catalog() if item["id"] == "github")["connected"])
            box.disconnect("github")
            self.assertEqual(box.fields("github"), {})
            self.assertEqual(box.vault.get("connector:github:token"), "")
            self.assertEqual(box.fields("gmail")["refresh_token"], SECRET_B)


class PromptAndBackupTests(unittest.TestCase):
    def test_prompt_history_tool_result_reply_and_log_hide_the_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.json"
            config.write_text(json.dumps({
                "name": "anna",
                "instructions": "Consigne " + SECRET,
                "routing": {"default": {
                    "base_url": "https://example.invalid/v1",
                    "model": "fake",
                    "api_key": SECRET,
                }},
            }), encoding="utf-8")
            seen = []

            def post(base_url, api_key, model, messages, tools=None):
                seen.append(json.dumps(messages, ensure_ascii=False))
                if tools and len(seen) == 1:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "1",
                            "function": {"name": "read_file", "arguments": json.dumps({"path": "note.txt"})},
                        }],
                    }
                return {"role": "assistant", "content": "echo " + SECRET}

            bot = Bot(config, root / "data", post=post)
            (bot.workspace / "note.txt").write_text("fichier " + SECRET, encoding="utf-8")
            bot.remember("fait " + SECRET)
            reply = bot.chat(
                "lis note.txt " + SECRET,
                brief="brief " + SECRET,
                history=[
                    {"role": "user", "text": "historique " + SECRET},
                    {"role": "assistant", "text": "vu " + SECRET},
                ],
            )
            blob = "\n".join(seen)
            self.assertNotIn(SECRET, blob)
            self.assertIn(MASK, blob)
            self.assertNotIn(SECRET, str(reply))
            self.assertIn(MASK, str(reply))
            memory_blob = _files(bot.memory.root)
            self.assertNotIn(SECRET, memory_blob)
            log_line = bot.vault.redact_log("erreur %s", ("panne " + SECRET,))
            self.assertNotIn(SECRET, log_line)
            self.assertIn(MASK, log_line)
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                bot.vault.redact_log("GET %s", ("/v1/x?k=" + SECRET,))
            self.assertNotIn(SECRET, buf.getvalue())

            def explode(base_url, api_key, model, messages, tools=None):
                raise ProviderError("HTTP 401 invalid " + SECRET)

            bot._post = explode
            with self.assertRaises(ProviderError) as raised:
                bot.chat("encore")
            self.assertNotIn(SECRET, str(raised.exception))
            self.assertIn(MASK, str(raised.exception))

    def test_backup_keeps_ciphertext_and_drops_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "app" / "data"
            home.mkdir(parents=True)
            vault = Vault(home)
            vault.put("GITHUB_TOKEN", SECRET)
            (home / "studio.json").write_text(json.dumps({"note": SECRET, "api_key": SECRET_B}), encoding="utf-8")
            (root / "app" / ".env").write_text("DEEPSEEK_API_KEY=" + SECRET_B + "\nPORT=8787\n", encoding="utf-8")
            (home / "vault.key").write_bytes(b"should-not-be-copied")
            dest = backup(home, root / "backups")
            blob = _files(dest)
            self.assertNotIn(SECRET, blob)
            self.assertNotIn(SECRET_B, blob)
            self.assertNotIn("should-not-be-copied", blob)
            self.assertIn("8787", (dest / ".env").read_text(encoding="utf-8"))
            self.assertTrue((dest / "data" / "vault.json").is_file())
            self.assertTrue((dest / "data" / "studio.json").is_file())
            self.assertFalse(any(path.name == "vault.key" for path in dest.rglob("*")))
            copied = json.loads((dest / "data" / "vault.json").read_text(encoding="utf-8"))
            self.assertIn("GITHUB_TOKEN", copied["secrets"])


class VaultHttpTests(unittest.TestCase):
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
        raw = res.read().decode("utf-8")
        status = res.status if hasattr(res, "status") else res.code
        if path == "/" or not raw.startswith("{") and not raw.startswith("["):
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

    def test_owner_manages_names_and_a_collaborator_is_refused(self):
        page = Path(__file__).resolve().parents[1] / "src" / "alwaysbot" / "page.html"
        source = page.read_text(encoding="utf-8")
        self.assertIn('id="open-vault"', source)
        self.assertIn(">Coffre</button>", source)
        self.assertIn('type="password"', source)
        self.assertIn("Supprimer", source)
        self.assertIn("escapeHtml(item.name)", source)
        self.assertNotIn("item.value", source)
        self.assertIn("isOwner()", source)
        served = self.call("owner", "/")
        self.assertEqual(served["_status"], 200)
        self.assertIn("Coffre", served["_raw"])
        self.assertNotIn(SECRET, served["_raw"])

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            created = self.call("owner", "/v1/vault", {"name": "MINIMAX_API_KEY", "value": SECRET})
        self.assertEqual(created["_status"], 200, created)
        self.assertNotIn(SECRET, created["_raw"])
        self.assertEqual(created["secrets"], [{"name": "MINIMAX_API_KEY"}])
        self.assertNotIn(SECRET, stderr.getvalue())
        listed = self.call("owner", "/v1/vault")
        self.assertEqual(listed["secrets"], [{"name": "MINIMAX_API_KEY"}])
        self.assertNotIn(SECRET, listed["_raw"])
        self.assertNotIn(SECRET, _files(self.home))
        replaced = self.call("owner", "/v1/vault", {"name": "MINIMAX_API_KEY", "value": SECRET_B})
        self.assertEqual(replaced["_status"], 200)
        self.assertNotIn(SECRET_B, replaced["_raw"])
        self.assertEqual(replaced["secrets"], [{"name": "MINIMAX_API_KEY"}])
        from alwaysbot.vault import Vault
        self.assertEqual(Vault.for_home(self.home).get("MINIMAX_API_KEY"), SECRET_B)
        self.assertNotIn(SECRET_B, _files(self.home))

        pid = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]["id"]
        self.join("owner", pid, "Lea")
        refused = self.call("lea", "/v1/vault", {"name": "AUTRE", "value": SECRET})
        self.assertEqual(refused["_status"], 403)
        self.assertNotIn(SECRET, refused["_raw"])
        self.assertEqual(self.call("lea", "/v1/vault")["_status"], 403)
        self.assertEqual(self.call("lea", "/v1/vault/delete", {"name": "MINIMAX_API_KEY"})["_status"], 403)
        self.assertEqual(Vault.for_home(self.home).get("MINIMAX_API_KEY"), SECRET_B)

        removed = self.call("owner", "/v1/vault/delete", {"name": "MINIMAX_API_KEY"})
        self.assertEqual(removed["_status"], 200)
        self.assertEqual(removed["secrets"], [])
        self.assertEqual(self.call("owner", "/v1/vault/delete", {"name": "MINIMAX_API_KEY"})["_status"], 404)


if __name__ == "__main__":
    unittest.main()

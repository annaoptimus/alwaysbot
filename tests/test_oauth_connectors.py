"""Agenda, Drive and Slack connect through an authorization window, like Gmail."""

import argparse
import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.connectors import (
    Connectors,
    exchange_slack_code,
    google_auth_url,
    scope_granted,
    slack_auth_url,
)

GOOGLE = "https://www.googleapis.com/auth/"


def id_token(email):
    payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode().rstrip("=")
    return "x." + payload + ".y"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class OAuthConnectorTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.main = main_module
        self.saved_env = {k: os.environ.get(k) for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET")}
        os.environ["GOOGLE_CLIENT_ID"] = "google-client"
        os.environ["GOOGLE_CLIENT_SECRET"] = "google-secret"
        os.environ["SLACK_CLIENT_ID"] = "slack-client"
        os.environ["SLACK_CLIENT_SECRET"] = "slack-secret"
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({"name": "AlwaysBot", "routing": {}}), encoding="utf-8")
        self.home = home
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
        self.cookie = ""
        self.call("/v1/me")
        self.google_reply = {}
        self.slack_reply = {}
        self.sent = []
        self.original_google = main_module.exchange_google_code
        self.original_slack = main_module.exchange_slack_code

        def fake_google(client_id, client_secret, code, verifier):
            self.sent.append(("google", client_id, code, verifier))
            return dict(self.google_reply)

        def fake_slack(client_id, client_secret, code):
            self.sent.append(("slack", client_id, code))
            return dict(self.slack_reply)

        main_module.exchange_google_code = fake_google
        main_module.exchange_slack_code = fake_slack

    def tearDown(self):
        self.main.exchange_google_code = self.original_google
        self.main.exchange_slack_code = self.original_slack
        for key, value in self.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def raw(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json", "Cookie": self.cookie})
        opener = urllib.request.build_opener(NoRedirect)
        try:
            res = opener.open(req, timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookie = got.split(";", 1)[0]
        return res.code, res.headers, res.read().decode("utf-8")

    def call(self, path, body=None):
        return json.loads(self.raw(path, body)[2])

    def start(self, service):
        code, headers, text = self.raw("/v1/connectors/" + service + "/start")
        location = headers.get("Location") or ""
        query = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)
        return code, location, {k: v[0] for k, v in query.items()}, text

    def listed(self):
        return {item["id"]: item for item in self.call("/v1/connectors")["connectors"]}

    def saved(self):
        path = self.home / "connectors.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    # --- URLs, scopes, PKCE ---

    def test_calendar_and_drive_are_ready_with_french_hints(self):
        listed = self.listed()
        for service in ("gmail", "calendar", "drive", "github", "slack"):
            self.assertTrue(listed[service]["ready"], service)
            self.assertFalse(listed[service]["connected"], service)
        self.assertIn("fenêtre Google", listed["calendar"]["hint"])
        self.assertIn("fenêtre Google", listed["drive"]["hint"])
        self.assertIn("Fenêtre Slack", listed["slack"]["hint"])
        self.assertEqual(listed["drive"]["name"], "Google Drive")

    def test_google_urls_keep_pkce_redirect_and_ask_readonly_scopes(self):
        expected = {"gmail": "gmail.readonly", "calendar": "calendar.readonly", "drive": "drive.readonly"}
        for service, scope in expected.items():
            code, location, query, _ = self.start(service)
            self.assertEqual(code, 302, service)
            self.assertTrue(location.startswith("https://accounts.google.com/o/oauth2/v2/auth?"), location)
            self.assertEqual(query["client_id"], "google-client")
            self.assertEqual(query["redirect_uri"], "http://127.0.0.1:8787/oauth/google")
            self.assertEqual(query["code_challenge_method"], "S256")
            self.assertEqual(query["scope"], "openid email " + GOOGLE + scope)
            self.assertTrue(query["state"])
            self.assertNotIn("password", location)
        # the default call stays Gmail, as before
        self.assertIn("gmail.readonly", google_auth_url("c", "s", "v"))

    def test_pkce_challenge_matches_the_verifier_kept_for_the_callback(self):
        _code, _location, query, _ = self.start("calendar")
        # a wrong state is refused, the right one exchanges with the matching verifier
        self.google_reply = {"id_token": id_token("huuchihoang@gmail.com"), "scope": "openid email " + GOOGLE + "calendar.readonly"}
        code, _h, _t = self.raw("/oauth/google?state=inconnu&code=abc")
        self.assertEqual(code, 400)
        code, _h, text = self.raw("/oauth/google?state=" + query["state"] + "&code=abc")
        self.assertEqual(code, 200, text)
        verifier = self.sent[-1][3]
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(query["code_challenge"], digest)

    def test_slack_url_is_the_slack_window_with_read_scopes(self):
        code, location, query, _ = self.start("slack")
        self.assertEqual(code, 302)
        self.assertTrue(location.startswith("https://slack.com/oauth/v2/authorize?"), location)
        self.assertEqual(query["client_id"], "slack-client")
        self.assertEqual(query["redirect_uri"], "http://127.0.0.1:8787/oauth/slack")
        for scope in ("channels:read", "channels:history", "users:read", "team:read"):
            self.assertIn(scope, query["scope"])
        self.assertNotIn("write", query["scope"])
        self.assertNotIn("slack-secret", location)
        self.assertIn("slack.com/oauth/v2/authorize", slack_auth_url("x", "y"))

    def test_missing_client_ids_give_a_clear_message(self):
        os.environ.pop("GOOGLE_CLIENT_ID")
        for service in ("gmail", "calendar", "drive"):
            code, location, _q, text = self.start(service)
            self.assertEqual(code, 200)
            self.assertEqual(location, "")
            self.assertIn("GOOGLE_CLIENT_ID", text)
        os.environ.pop("SLACK_CLIENT_SECRET")
        code, location, _q, text = self.start("slack")
        self.assertEqual(location, "")
        self.assertNotIn("SLACK_CLIENT_ID", text)
        self.assertIn("SLACK_CLIENT_SECRET", text)
        os.environ.pop("SLACK_CLIENT_ID")
        _c, location, _q, text = self.start("slack")
        self.assertEqual(location, "")
        self.assertIn("SLACK_CLIENT_ID et SLACK_CLIENT_SECRET", text)

    # --- callbacks and separate storage ---

    def test_each_google_service_is_saved_on_its_own_without_erasing_gmail(self):
        Connectors(self.home / "connectors.json").save("gmail", {"email": "huuchihoang@gmail.com", "refresh_token": "gmail-refresh"})
        for service, scope in (("calendar", "calendar.readonly"), ("drive", "drive.readonly")):
            _c, _l, query, _t = self.start(service)
            self.google_reply = {
                "id_token": id_token("huuchihoang@gmail.com"),
                "refresh_token": service + "-refresh",
                "access_token": service + "-access",
                "scope": "openid https://www.googleapis.com/auth/userinfo.email " + GOOGLE + scope,
            }
            code, _h, text = self.raw("/oauth/google?state=" + query["state"] + "&code=c-" + service)
            self.assertEqual(code, 200, text)
            self.assertIn("est connecté pour huuchihoang@gmail.com", text)
        box = Connectors(self.home / "connectors.json")
        self.assertEqual(box.fields("gmail")["refresh_token"], "gmail-refresh")
        self.assertEqual(box.fields("calendar")["refresh_token"], "calendar-refresh")
        self.assertEqual(box.fields("drive")["refresh_token"], "drive-refresh")
        raw = (self.home / "connectors.json").read_text(encoding="utf-8")
        self.assertNotIn("gmail-refresh", raw)
        self.assertNotIn("calendar-refresh", raw)
        self.assertNotIn("drive-refresh", raw)
        self.assertEqual(self.saved()["gmail"]["email"], "huuchihoang@gmail.com")
        listed = self.listed()
        for service in ("gmail", "calendar", "drive"):
            self.assertTrue(listed[service]["connected"])
            self.assertEqual(listed[service]["account"], "huuchihoang@gmail.com")

    def test_a_state_is_used_once(self):
        _c, _l, query, _t = self.start("drive")
        self.google_reply = {"id_token": id_token("huuchihoang@gmail.com"), "scope": GOOGLE + "drive.readonly"}
        self.assertEqual(self.raw("/oauth/google?state=" + query["state"] + "&code=c")[0], 200)
        self.assertEqual(self.raw("/oauth/google?state=" + query["state"] + "&code=c")[0], 400)

    def test_missing_scope_does_not_mark_connected(self):
        _c, _l, query, _t = self.start("calendar")
        self.google_reply = {"id_token": id_token("huuchihoang@gmail.com"), "access_token": "a", "scope": "openid email " + GOOGLE + "gmail.readonly"}
        code, _h, text = self.raw("/oauth/google?state=" + query["state"] + "&code=c")
        self.assertEqual(code, 403)
        self.assertIn("Google Agenda n'est pas connecté", text)
        self.assertNotIn("calendar", self.saved())

    def test_google_account_not_allowed_is_refused_for_drive(self):
        _c, _l, query, _t = self.start("drive")
        self.google_reply = {"id_token": id_token("intrus@example.com"), "scope": GOOGLE + "drive.readonly"}
        code, _h, text = self.raw("/oauth/google?state=" + query["state"] + "&code=c")
        self.assertEqual(code, 403)
        self.assertIn("pas autorisé", text)
        self.assertEqual(self.saved(), {})

    def test_denied_google_window_is_not_connected(self):
        _c, _l, query, _t = self.start("drive")
        code, _h, text = self.raw("/oauth/google?state=" + query["state"] + "&error=access_denied")
        self.assertEqual(code, 400)
        self.assertIn("Google Drive", text)
        self.assertEqual(self.saved(), {})

    def test_slack_callback_keeps_the_token_on_the_server(self):
        _c, _l, query, _t = self.start("slack")
        self.slack_reply = {"ok": True, "access_token": "xoxb-secret-token", "scope": "channels:read,channels:history,users:read,team:read", "team": {"name": "Chismile", "id": "T1"}}
        code, _h, text = self.raw("/oauth/slack?state=" + query["state"] + "&code=s1")
        self.assertEqual(code, 200, text)
        self.assertIn("Slack est connecté pour Chismile", text)
        self.assertNotIn("xoxb-secret-token", text)
        self.assertEqual(Connectors(self.home / "connectors.json").fields("slack")["token"], "xoxb-secret-token")
        self.assertNotIn("xoxb-secret-token", (self.home / "connectors.json").read_text(encoding="utf-8"))
        _c, _h, listing = self.raw("/v1/connectors")
        self.assertNotIn("xoxb-secret-token", listing)
        slack = self.listed()["slack"]
        self.assertTrue(slack["connected"])
        self.assertEqual(slack["account"], "Chismile")

    def test_slack_refusal_or_foreign_state_is_not_connected(self):
        _c, _l, google_query, _t = self.start("gmail")
        self.assertEqual(self.raw("/oauth/slack?state=" + google_query["state"] + "&code=s")[0], 400)
        _c, _l, query, _t = self.start("slack")
        self.slack_reply = {"ok": False, "error": "invalid_code"}
        code, _h, text = self.raw("/oauth/slack?state=" + query["state"] + "&code=s2")
        self.assertEqual(code, 400)
        self.assertIn("Slack", text)
        _c, _l, query, _t = self.start("slack")
        code, _h, _t = self.raw("/oauth/slack?state=" + query["state"] + "&error=access_denied")
        self.assertEqual(code, 400)
        self.assertNotIn("slack", self.saved())

    def test_remove_works_for_one_service_only(self):
        box = Connectors(self.home / "connectors.json")
        box.save("gmail", {"email": "a@b"})
        box.save("calendar", {"email": "a@b"})
        self.call("/v1/connectors/disconnect", {"id": "calendar"})
        listed = self.listed()
        self.assertFalse(listed["calendar"]["connected"])
        self.assertTrue(listed["gmail"]["connected"])

    def test_no_password_for_google_services_or_slack(self):
        for service, word in (("calendar", "fenêtre Google"), ("drive", "fenêtre Google"), ("slack", "fenêtre Slack")):
            result = self.call("/v1/connectors/connect", {"id": service, "secret": "motdepasse"})
            self.assertIn(word, result.get("error", ""))
        self.assertEqual(self.saved(), {})

    def test_secrets_are_never_listed(self):
        box = Connectors(self.home / "connectors.json")
        box.save("drive", {"email": "a@b", "refresh_token": "drive-secret"})
        box.save("slack", {"token": "slack-secret", "team": "Equipe"})
        _c, _h, listing = self.raw("/v1/connectors")
        self.assertNotIn("drive-secret", listing)
        self.assertNotIn("slack-secret", listing)
        self.assertIn("Equipe", listing)

    def test_scope_granted_helper(self):
        self.assertTrue(scope_granted("", GOOGLE + "drive.readonly"))
        self.assertTrue(scope_granted("openid," + GOOGLE + "drive.readonly", GOOGLE + "drive.readonly"))
        self.assertFalse(scope_granted("openid email", GOOGLE + "drive.readonly"))

    def test_slack_exchange_posts_the_code_and_secret(self):
        seen = {}

        def post(body):
            seen.update({k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()})
            return {"ok": True}

        exchange_slack_code("id", "secret", "the-code", post=post)
        self.assertEqual(seen["code"], "the-code")
        self.assertEqual(seen["client_secret"], "secret")
        self.assertEqual(seen["redirect_uri"], "http://127.0.0.1:8787/oauth/slack")


if __name__ == "__main__":
    unittest.main()

import base64
import json
import unittest
import tempfile
from pathlib import Path

from alwaysbot.connectors import Connectors, email_from_id_token, google_auth_url


class ConnectorTests(unittest.TestCase):
    def test_a_secret_is_stored_but_not_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Connectors(Path(tmp) / "connectors.json")
            gmail = next(item for item in box.catalog() if item["id"] == "gmail")
            self.assertFalse(gmail["connected"])
            self.assertIn("Fenêtre Google", gmail["hint"])
            box.save("gmail", {"email": "annaoptimusgg@gmail.com", "refresh_token": "secret"})
            listed = next(item for item in box.catalog() if item["id"] == "gmail")
            self.assertTrue(listed["connected"])
            self.assertNotIn("secret", str(listed))
            box.disconnect("gmail")
            self.assertFalse(next(item for item in box.catalog() if item["id"] == "gmail")["connected"])

    def test_google_url_uses_pkce_and_not_a_password(self):
        url = google_auth_url("client", "state", "verifier-verifier-verifier")
        self.assertIn("accounts.google.com", url)
        self.assertIn("code_challenge=", url)
        self.assertIn("gmail.readonly", url)
        self.assertNotIn("password", url)
        payload = base64.urlsafe_b64encode(json.dumps({"email": "annaoptimusgg@gmail.com"}).encode()).decode().rstrip("=")
        self.assertEqual(email_from_id_token("x." + payload + ".y"), "annaoptimusgg@gmail.com")

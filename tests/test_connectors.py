import tempfile
import unittest
from pathlib import Path

from alwaysbot.connectors import Connectors, gmail_subjects


class ConnectorTests(unittest.TestCase):
    def test_a_secret_is_stored_but_not_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Connectors(Path(tmp) / "connectors.json")
            gmail = next(item for item in box.catalog() if item["id"] == "gmail")
            self.assertFalse(gmail["connected"])
            box.save("gmail", {"email": "annaoptimusgg@gmail.com", "password": "secret"})
            listed = next(item for item in box.catalog() if item["id"] == "gmail")
            self.assertTrue(listed["connected"])
            self.assertNotIn("secret", str(listed))
            self.assertEqual(box.fields("gmail")["email"], "annaoptimusgg@gmail.com")
            box.disconnect("gmail")
            self.assertFalse(next(item for item in box.catalog() if item["id"] == "gmail")["connected"])

    def test_gmail_uses_the_given_login(self):
        seen = {}

        def login(email, password):
            seen["email"] = email
            seen["password"] = password
            return ["Facture"]

        self.assertEqual(gmail_subjects("a@b.c", "secret", login), ["Facture"])
        self.assertEqual(seen["password"], "secret")

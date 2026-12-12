import tempfile
import unittest
from pathlib import Path

from alwaysbot.auth import Gate


class GateTests(unittest.TestCase):
    def test_only_the_allowed_account_can_enter(self):
        with tempfile.TemporaryDirectory() as tmp:
            users = Path(tmp) / "users.json"
            users.write_text('{"users":[{"email":"annaoptimusgg@gmail.com","name":"Anna"}]}', encoding="utf-8")
            gate = Gate(users, Path(tmp) / "auth.json")
            token, error = gate.login("autre@example.com", "motdepasse")
            self.assertIsNone(token)
            self.assertIn("pas encore", error)
            token, error = gate.login("annaoptimusgg@gmail.com", "court")
            self.assertIsNone(token)
            token, error = gate.login("AnnaOptimusgg@gmail.com", "motdepasse")
            self.assertTrue(token)
            self.assertEqual(error, "")
            self.assertEqual(gate.email_for(token), "annaoptimusgg@gmail.com")
            again, _ = gate.login("annaoptimusgg@gmail.com", "mauvaisxx")
            self.assertIsNone(again)

    def test_google_mail_must_match_the_allow_list(self):
        from alwaysbot.auth import verified_google_email

        email, error = verified_google_email(
            {"aud": "client", "email": "annaoptimusgg@gmail.com", "email_verified": "true"},
            "client",
        )
        self.assertEqual(email, "annaoptimusgg@gmail.com")
        self.assertEqual(error, "")
        email, error = verified_google_email(
            {"aud": "autre", "email": "annaoptimusgg@gmail.com", "email_verified": "true"},
            "client",
        )
        self.assertIsNone(email)
        with tempfile.TemporaryDirectory() as tmp:
            users = Path(tmp) / "users.json"
            users.write_text('{"users":[{"email":"annaoptimusgg@gmail.com","name":"Anna"}]}', encoding="utf-8")
            gate = Gate(users, Path(tmp) / "auth.json")
            token, error = gate.accept("quelquun@gmail.com")
            self.assertIsNone(token)
            token, error = gate.accept("annaoptimusgg@gmail.com")
            self.assertTrue(token)
            self.assertEqual(error, "")

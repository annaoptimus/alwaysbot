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

    def test_the_pc_is_the_owner_and_the_phone_needs_tailscale(self):
        from alwaysbot.auth import identity_email

        email, error = identity_email("127.0.0.1", "", "annaoptimusgg@gmail.com")
        self.assertEqual(email, "annaoptimusgg@gmail.com")
        self.assertEqual(error, "")
        email, _ = identity_email("127.0.0.1", "AnnaOptimusgg@gmail.com", "autre@example.com")
        self.assertEqual(email, "annaoptimusgg@gmail.com")
        email, error = identity_email("100.120.244.87", "annaoptimusgg@gmail.com", "annaoptimusgg@gmail.com")
        self.assertIsNone(email)
        self.assertIn("Tailscale", error)

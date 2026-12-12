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

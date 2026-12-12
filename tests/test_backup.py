import tempfile
import unittest
from pathlib import Path

from alwaysbot.backup import backup


class BackupTests(unittest.TestCase):
    def test_backup_keeps_data_and_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "app" / "data"
            home.mkdir(parents=True)
            (home / "studio.json").write_text('{"bots":[]}', encoding="utf-8")
            (home / "note.txt").write_text("voir secret-valeur-longue", encoding="utf-8")
            (root / "app" / ".env").write_text("MINIMAX_API_KEY=secret-valeur-longue\nPORT=8787\n", encoding="utf-8")
            dest = backup(home, root / "backups")
            self.assertTrue((dest / "data" / "studio.json").exists())
            env = (dest / ".env").read_text(encoding="utf-8")
            self.assertNotIn("secret-valeur-longue", env)
            self.assertIn("8787", env)
            blob = []
            for path in dest.rglob("*"):
                if path.is_file():
                    blob.append(path.read_text(encoding="utf-8", errors="ignore"))
            self.assertNotIn("secret-valeur-longue", "\n".join(blob))

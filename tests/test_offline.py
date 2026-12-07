import tempfile
import unittest
from pathlib import Path

from alwaysbot.offline import Offline


class OfflineTests(unittest.TestCase):
    def test_ask_waits_until_someone_sends(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Offline(Path(tmp) / "offline.json")
            box.set_mode("ask")
            box.set_online(False)
            box.enqueue("prépare la facture", "principal")
            self.assertEqual(box.state()["waiting"], 1)
            waiting = box.take_waiting()
            self.assertEqual(waiting[0]["text"], "prépare la facture")
            self.assertEqual(box.state()["waiting"], 0)

    def test_local_is_finished_on_the_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Offline(Path(tmp) / "offline.json")
            box.set_mode("local")
            item = box.enqueue("note ça", "principal", "réponse locale")
            self.assertEqual(item["status"], "done")
            self.assertEqual(box.take_to_improve(), [])

    def test_improve_notifies_only_when_the_answer_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Offline(Path(tmp) / "offline.json")
            box.set_mode("improve")
            same = box.enqueue("question", "principal", "pareil")
            box.finish_improvement(same["id"], "pareil")
            self.assertEqual(box.state()["notices"], [])
            changed = box.enqueue("question", "principal", "brouillon")
            notice = box.finish_improvement(changed["id"], "version en ligne")
            self.assertEqual(notice["title"], "Réponse améliorée")
            self.assertEqual(notice["before"], "brouillon")
            self.assertEqual(notice["after"], "version en ligne")
            box.dismiss(notice["id"])
            self.assertEqual(box.state()["notices"], [])

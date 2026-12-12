import tempfile
import unittest
from pathlib import Path

from alwaysbot.studio import Studio


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = Studio(Path(self.tmp.name) / "studio.json")
        self.bot = self.studio.view()["bots"][0]

    def tearDown(self):
        self.tmp.cleanup()

    def chat(self, first, *rest):
        chat = self.studio.open_chat(self.bot["id"])
        self.studio.add_message(chat["id"], "user", first)
        for text in rest:
            self.studio.add_message(chat["id"], "assistant", text)
        return chat

    def chats(self, query):
        return [item for item in self.studio.search(query) if item["kind"] == "chat"]

    def test_finds_text_inside_messages_not_only_titles(self):
        chat = self.chat("Question du jour", "Le rendez-vous Invisalign est mardi à 14h.")
        hits = self.chats("invisalign")
        self.assertEqual([hit["id"] for hit in hits], [chat["id"]])
        self.assertEqual(hits[0]["where"], "text")
        self.assertEqual(hits[0]["snippet"]["match"], "Invisalign")
        self.assertIn("rendez-vous", hits[0]["snippet"]["before"])
        self.assertEqual(hits[0]["message"], 1)

    def test_accents_and_case_do_not_matter(self):
        chat = self.chat("Démarches", "Le dossier d'EXPATRIATION est prêt.")
        self.assertEqual([hit["id"] for hit in self.chats("expatriation")], [chat["id"]])
        self.assertEqual([hit["id"] for hit in self.chats("demarches")], [chat["id"]])
        hit = self.chats("EXPATRIATION")[0]
        self.assertEqual(hit["snippet"]["match"], "EXPATRIATION")

    def test_title_match_without_text_match(self):
        chat = self.chat("Budget vacances")
        hits = self.chats("vacances")
        self.assertEqual(hits[0]["id"], chat["id"])

    def test_counts_and_orders_newest_first(self):
        old = self.chat("un", "chat chat chat")
        new = self.chat("deux", "un seul chat")
        data = self.studio._read()
        for chat in data["chats"]:
            if chat["id"] == old["id"]:
                chat["updated_at"] -= 60
        self.studio._write(data)
        hits = self.chats("chat")
        self.assertEqual([hit["id"] for hit in hits], [new["id"], old["id"]])
        self.assertEqual(hits[1]["count"], 3)

    def test_bots_and_projects_by_name(self):
        project = self.studio.add_project("AlwaysBot")
        kinds = {(item["kind"], item["id"]) for item in self.studio.search("alwaysbot")}
        self.assertIn(("project", project["id"]), kinds)

    def test_empty_or_unknown_query(self):
        self.chat("rien", "de spécial")
        self.assertEqual(self.studio.search("   "), [])
        self.assertEqual(self.studio.search("zzzz-introuvable"), [])

    def test_snippet_keeps_positions_across_lines(self):
        chat = self.chat("notes", "ligne un\nligne deux avec le mot cible ici\nligne trois")
        snippet = self.chats("cible")[0]["snippet"]
        self.assertEqual(snippet["match"], "cible")
        self.assertIn("mot", snippet["before"])
        self.assertNotIn("\n", snippet["before"] + snippet["after"])


if __name__ == "__main__":
    unittest.main()

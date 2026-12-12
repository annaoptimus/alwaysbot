"""Mémoire en graphe : nœuds, liens, suppression, fichier cassé, sélection, HTTP."""

import argparse
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.memory import Memory
from alwaysbot.studio import Studio
from alwaysbot.tools import execute


class GraphTests(unittest.TestCase):
    def test_nodes_links_dedup_and_stable_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = Memory(Path(tmp))
            first = memory.add_node("fact", "Le client Dupont habite à Uccle")
            again = memory.add_node("fact", "  le   client dupont habite à uccle ")
            second = memory.add_node("fact", "Dupont aime le thé vert")
            third = memory.add_node("fact", "La lune est grise ce soir")
            self.assertEqual(first, again)
            self.assertEqual(first, "n1")
            self.assertEqual(second, "n2")
            self.assertEqual(memory.node(first)["weight"], 2)
            graph = memory.graph()
            self.assertEqual(len(graph["nodes"]), 3)
            linked = {frozenset((link["from"], link["to"])) for link in graph["links"]}
            self.assertIn(frozenset((first, second)), linked)
            self.assertTrue(all(third not in pair for pair in linked))
            self.assertTrue(memory.link(first, third, "rappelé par"))
            self.assertTrue(memory.link(first, third, "rappelé par"))
            rels = [link["rel"] for link in memory.graph()["links"] if third in (link["from"], link["to"])]
            self.assertEqual(rels, ["rappelé par"])
            self.assertFalse(memory.link(first, "n99", "lié"))
            self.assertTrue(memory.remove_node(first))
            self.assertIsNone(memory.node(first))
            self.assertFalse(any(first in (link["from"], link["to"]) for link in memory.graph()["links"]))
            self.assertFalse(any(link["rel"] == "rappelé par" for link in memory.graph()["links"]))
            fresh = memory.add_node("person", "Camille tient la comptabilité")
            self.assertNotEqual(fresh, first)
            self.assertEqual(fresh, "n4")

    def test_missing_and_corrupt_graph_are_rebuilt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            memory = Memory(root)
            memory.graph_path.unlink()
            self.assertEqual(memory.add_node("concept", "La TVA belge"), "n1")
            memory.graph_path.write_text("{pas du json", encoding="utf-8")
            self.assertEqual(memory.add_node("episode", "Réunion de mars"), "n1")
            stored = json.loads(memory.graph_path.read_text(encoding="utf-8"))
            self.assertEqual(stored["nodes"][0]["text"], "Réunion de mars")
            memory.graph_path.write_text(json.dumps({"nodes": "non", "links": 4}), encoding="utf-8")
            self.assertEqual(memory.graph()["nodes"], [])
            self.assertEqual(memory.add_node("fact", "Toujours là"), "n1")

    def test_select_follows_links_without_touching_the_stable_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = Memory(Path(tmp))
            memory.write_stable("system.md", "Tu es AlwaysBot.")
            home = memory.add_node("fact", "Le client Dupont habite à Uccle")
            memory.add_node("fact", "Dupont aime le thé vert")
            moon = memory.add_node("fact", "La lune est grise ce soir")
            meeting = memory.add_node("episode", "Réunion de mars au cabinet")
            self.assertTrue(memory.link(home, meeting, "rappelé par"))
            found = [node["text"] for node in memory.select("Uccle")]
            self.assertIn("Le client Dupont habite à Uccle", found)
            self.assertIn("Dupont aime le thé vert", found)
            self.assertIn("Réunion de mars au cabinet", found)
            self.assertNotIn("La lune est grise ce soir", found)
            self.assertNotEqual(moon, "")
            messages = memory.messages("Uccle")
            self.assertEqual(messages[0], {"role": "system", "content": "Tu es AlwaysBot."})
            self.assertIn("thé vert", messages[-1]["content"])
            self.assertIn("Réunion de mars", messages[-1]["content"])
            self.assertTrue(messages[-1]["content"].endswith("Uccle"))
            self.assertNotIn("thé vert", messages[0]["content"])

    def test_unrelated_facts_stay_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = Memory(Path(tmp))
            memory.add_node("fact", "La TVA belge est un sujet de comptabilité")
            memory.add_node("fact", "Le ciel est bleu aujourd'hui")
            found = memory.select("quelle TVA")
            self.assertEqual(len(found), 1)
            self.assertIn("TVA", found[0]["text"])

    def test_remember_tool_links_related_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            memory = Memory(root / "memory")
            first = execute("remember", {"text": "Dupont habite Uccle"}, root, memory)
            second = execute("remember", {"text": "Dupont aime le thé"}, root, memory)
            self.assertTrue(first.startswith("remembered n"))
            self.assertTrue(second.startswith("remembered n"))
            self.assertEqual(len(memory.graph()["links"]), 1)
            self.assertEqual(execute("remember", {"text": "  "}, root, memory), "error: missing text")

    def test_project_fact_becomes_a_node_for_the_bot_that_works_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            bot = studio.add_bot("Accueil", "Cabinet")
            project = studio.add_project("Cabinet")
            studio.open_chat(bot["id"], project["id"])
            studio.remember(bot["id"], "Dupont habite à Uccle")
            studio.add_project_memory(project["id"], "owner", "Dupont paie ses factures à Uccle")
            graph = studio.memory_view(bot["id"])["graph"]
            kinds = {node["text"]: node["kind"] for node in graph["nodes"]}
            self.assertEqual(kinds["Dupont habite à Uccle"], "fact")
            self.assertEqual(kinds["Dupont paie ses factures à Uccle"], "project")
            self.assertTrue(graph["links"])
            studio.remove_project_memory(project["id"], "owner", 0)
            left = studio.memory_view(bot["id"])["graph"]
            self.assertFalse(any(node["kind"] == "project" for node in left["nodes"]))
            listed = studio.add_project_memory(project["id"], "owner", "Le code du portail est 1204")
            self.assertEqual(listed, ["Le code du portail est 1204"])

    def test_model_sees_a_neighbor_after_the_stable_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "bot.json"
            config.write_text(json.dumps({
                "name": "anna",
                "instructions": "Tu es AlwaysBot.",
                "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
            }), encoding="utf-8")
            seen = []

            def post(base_url, api_key, model, messages):
                seen.append(messages)
                return "ok"

            home = root / "data"
            studio = Studio(home / "studio.json")
            row = studio.add_bot("Memo", "Notes")
            memory = Memory(home / row["home"] / "memory")
            memory.add_node("fact", "Dupont habite à Uccle")
            memory.add_node("fact", "Dupont aime le thé vert")
            chat = studio.open_chat(row["id"])
            bot = Bot(config, home, post=post)
            bot.chat("Où est Uccle ?", studio.bot_brief(chat["id"]), [], agent_id=row["id"])
            system = seen[-1][0]["content"]
            question = seen[-1][-1]["content"]
            self.assertTrue(system.startswith("Tu es AlwaysBot."))
            self.assertNotIn("thé vert", system)
            self.assertIn("thé vert", question)
            self.assertTrue(question.endswith("Où est Uccle ?"))


class GraphHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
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
        self.cookies = {}
        self.call("owner", "/v1/me")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, who, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json", "Cookie": self.cookies.get(who, "")}
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookies[who] = got.split(";", 1)[0]
        payload = json.loads(res.read().decode("utf-8"))
        payload["_status"] = res.status if hasattr(res, "status") else res.code
        return payload

    def test_http_graph_add_link_delete_and_guest(self):
        studio = self.call("owner", "/v1/studio")
        bot_id = studio["bots"][0]["id"]
        added = self.call("owner", "/v1/memory", {"bot_id": bot_id, "text": "Dupont habite à Uccle"})
        self.assertEqual(added["_status"], 200, added)
        self.assertEqual(added["memory"], ["Dupont habite à Uccle"])
        self.assertEqual(added["graph"]["nodes"][0]["text"], "Dupont habite à Uccle")
        second = self.call("owner", "/v1/memory", {"bot_id": bot_id, "text": "La lune est grise ce soir", "kind": "episode"})
        self.assertEqual(second["_status"], 200, second)
        nodes = {node["text"]: node for node in second["graph"]["nodes"]}
        self.assertEqual(nodes["La lune est grise ce soir"]["kind"], "episode")
        home_id = nodes["Dupont habite à Uccle"]["id"]
        moon_id = nodes["La lune est grise ce soir"]["id"]
        linked = self.call("owner", "/v1/bots/memory/link", {"id": bot_id, "from": home_id, "to": moon_id, "rel": "rappelé par"})
        self.assertEqual(linked["_status"], 200, linked)
        self.assertEqual(linked["graph"]["links"][0]["rel"], "rappelé par")
        view = self.call("owner", "/v1/bots/memory?id=" + bot_id)
        self.assertEqual(view["_status"], 200)
        self.assertEqual(len(view["graph"]["links"]), 1)
        gone = self.call("owner", "/v1/bots/memory/unlink", {"id": bot_id, "from": home_id, "to": moon_id, "rel": "rappelé par"})
        self.assertEqual(gone["graph"]["links"], [])
        deleted = self.call("owner", "/v1/bots/memory/delete", {"id": bot_id, "node": home_id})
        self.assertEqual(deleted["_status"], 200, deleted)
        self.assertNotIn("Dupont habite à Uccle", [node["text"] for node in deleted["graph"]["nodes"]])
        self.assertNotIn("Dupont habite à Uccle", deleted["memory"])
        self.assertEqual(self.call("owner", "/v1/bots/memory?id=b999")["_status"], 404)
        self.assertEqual(self.call("owner", "/v1/memory", {"bot_id": bot_id, "kind": "cuisine"})["_status"], 400)
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        self.call("owner", "/v1/chats", {"bot_id": bot_id, "project_id": project["id"]})
        remembered = self.call("owner", "/v1/projects/memory", {"project": project["id"], "text": "Le portail du cabinet est au 12"})
        self.assertEqual(remembered["_status"], 200, remembered)
        self.assertIn("Le portail du cabinet est au 12", remembered["memory"])
        graph = self.call("owner", "/v1/bots/memory?id=" + bot_id)["graph"]
        self.assertTrue(any(node["kind"] == "project" and "portail" in node["text"] for node in graph["nodes"]))
        invited = self.call("owner", "/v1/projects/invite", {"project": project["id"], "who": "Luan"})
        self.call("visitor", "/v1/invite/accept", {"token": invited["member"]["invite_token"]})
        self.assertEqual(self.call("visitor", "/v1/bots/memory?id=" + bot_id)["_status"], 403)
        self.assertEqual(self.call("visitor", "/v1/memory", {"bot_id": bot_id, "text": "secret"})["_status"], 403)
        shared = self.call("visitor", "/v1/projects/memory", {"project": project["id"], "text": "Luan préfère le matin"})
        self.assertEqual(shared["_status"], 200, shared)
        self.assertIn("Luan préfère le matin", shared["memory"])


if __name__ == "__main__":
    unittest.main()

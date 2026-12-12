"""Le bot navigue sur le web dans son environnement, et l'humain peut voir et intervenir."""

import argparse
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import alwaysbot.__main__ as main_module
from alwaysbot.bot import TOOL_GUIDE, Bot
from alwaysbot.browse import SEARCH_URL, WIKI_URL, Web, public_url
from alwaysbot.tools import describe_step

SECRET = "supersecretTOKEN1234567890abcdef"
PASSWORD = "hunter2"
HOME = """<!doctype html>
<html><head><title>Exemple</title></head><body>
<p>Bonjour le monde. API_KEY=abcd1234efgh</p>
<a href="/suite">La suite</a>
<a href="https://example.com/autre?token=%s">Lien secret</a>
<form action="/suite" method="get">
  <label for="q">Recherche</label>
  <input id="q" name="q" type="text">
  <label for="pw">Mot de passe</label>
  <input id="pw" name="password" type="password">
  <input type="hidden" name="token" value="%s">
</form>
</body></html>""" % (SECRET, SECRET)
SUITE = "<html><head><title>Suite</title></head><body><p>Page suite, sans secret.</p></body></html>"
RESULTS = '<html><head><title>Résultats</title></head><body><a href="https://example.com/suite">Un résultat</a><p>trois résultats</p></body></html>'


def resolve(host):
    name = str(host or "").lower().rstrip(".")
    if name in {"example.com", "html.duckduckgo.com", "fr.wikipedia.org"}:
        return ["93.184.216.34"]
    if name == "rebind.example":
        return ["93.184.216.34", "127.0.0.1"]
    return ["10.0.0.1"]


class Fetch:
    def __init__(self):
        self.urls = []
        self.search_down = False

    def __call__(self, url, method, body):
        self.urls.append((method, url))
        if url.startswith("https://example.com/redir"):
            return 302, "http://127.0.0.1/secret", "text/html", b""
        if "html.duckduckgo.com" in url:
            if self.search_down:
                return 503, "", "text/html", b"non"
            return 200, "", "text/html", RESULTS.encode()
        if "wikipedia.org" in url:
            return 200, "", "text/html", RESULTS.encode()
        if "/suite" in url:
            return 200, "", "text/html", SUITE.encode()
        if url.startswith("https://example.com"):
            return 200, "", "text/html", HOME.encode()
        return 200, "", "text/html", b"<html><title>Autre</title><p>autre</p></html>"


def web(root, fetch=None):
    session = Web(root, fetch=fetch or Fetch(), resolve=resolve)
    return session


class BrowseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fetch = Fetch()
        self.web = web(self.root, self.fetch)

    def tearDown(self):
        self.tmp.cleanup()

    def test_private_addresses_are_refused(self):
        blocked = [
            "http://127.0.0.1/",
            "http://localhost/",
            "http://10.0.0.1/admin",
            "http://192.168.1.20/",
            "http://169.254.169.254/latest",
            "http://[::1]/",
            "file:///etc/passwd",
            "http://user:pass@example.com/secret",
            "http://metadata.google.internal/",
            "http://printer.local/",
            "http://rebind.example/hidden",
            "http://2130706433/",
        ]
        for url in blocked:
            with self.subTest(url=url):
                with self.assertRaises(ValueError) as caught:
                    self.web.act("b1", "open", "bot", url=url)
                self.assertNotIn(PASSWORD, str(caught.exception))
                self.assertNotIn(SECRET, str(caught.exception))
                self.assertNotIn("pass@", str(caught.exception))
        self.assertEqual(self.fetch.urls, [])
        saved = self.web.view("b1")
        self.assertEqual(saved["url"], "")
        self.assertFalse(saved["steps"][-1]["ok"])

    def test_open_follow_read_search_and_fill_without_secrets(self):
        opened = self.web.act("b1", "open", "bot", url="example.com")
        self.assertEqual(opened["url"], "https://example.com/")
        self.assertEqual(opened["title"], "Exemple")
        self.assertIn("Bonjour le monde", opened["readable"])
        self.assertNotIn("abcd1234efgh", opened["readable"])
        self.assertEqual(opened["links"][0]["text"], "La suite")
        self.assertNotIn(SECRET, json.dumps(opened))
        self.assertTrue(all(field["name"] != "token" for field in opened["fields"]))
        password = next(field for field in opened["fields"] if field["secret"])
        self.assertEqual(password["value"], "")
        followed = self.web.act("b1", "follow", "bot", link="1")
        self.assertEqual(followed["title"], "Suite")
        self.assertIn("Page suite", followed["readable"])
        self.web.act("b1", "open", "bot", url="https://example.com/")
        filled = self.web.act("b1", "fill", "bot", field="2", value=PASSWORD)
        self.assertEqual(filled["title"], "Suite")
        self.assertNotIn(PASSWORD, json.dumps(filled))
        self.assertNotIn(SECRET, json.dumps(filled))
        sent = self.fetch.urls[-1][1]
        self.assertIn(SECRET, sent)
        self.assertIn(PASSWORD, sent)
        disk = (self.root / "agents" / "b1" / "web" / "session.json").read_text(encoding="utf-8")
        self.assertNotIn(PASSWORD, disk)
        self.assertNotIn(SECRET, disk)
        self.assertNotIn("abcd1234efgh", disk)
        again = Web(self.root, fetch=self.fetch, resolve=resolve).view("b1")
        self.assertEqual(again["title"], "Suite")
        self.assertNotIn(PASSWORD, json.dumps(again))
        read = self.web.act("b1", "read", "bot")
        self.assertEqual(read["title"], "Suite")
        self.fetch.search_down = True
        found = self.web.act("b1", "search", "bot", query="toujours")
        self.assertEqual(found["steps"][-1]["action"], "chercher")
        self.assertIn("toujours", found["steps"][-1]["summary"])
        self.assertTrue(any(url.startswith(WIKI_URL) for _method, url in self.fetch.urls))
        with self.assertRaises(ValueError):
            self.web.act("b1", "search", "bot", query="password=" + PASSWORD)
        disk = (self.root / "agents" / "b1" / "web" / "session.json").read_text(encoding="utf-8")
        self.assertNotIn(PASSWORD, disk)

    def test_the_human_can_take_correct_stop_and_hand_back(self):
        self.web.act("b1", "open", "bot", url="https://example.com/")
        with self.assertRaises(ValueError) as caught:
            self.web.act("b1", "open", "humain", url="https://example.com/suite")
        self.assertIn("main", str(caught.exception))
        taken = self.web.act("b1", "take", "humain")
        self.assertEqual(taken["control"], "humain")
        self.assertFalse(taken["stopped"])
        with self.assertRaises(ValueError) as caught:
            self.web.act("b1", "follow", "bot", link="1")
        self.assertIn("pris la main", str(caught.exception))
        self.assertEqual(self.web.view("b1")["title"], "Exemple")
        corrected = self.web.act("b1", "correct", "humain", url="https://example.com/suite")
        self.assertEqual(corrected["title"], "Suite")
        self.assertEqual(corrected["steps"][-1]["action"], "corriger")
        self.assertEqual(corrected["steps"][-1]["by"], "humain")
        stopped = self.web.act("b1", "stop", "humain")
        self.assertTrue(stopped["stopped"])
        with self.assertRaises(ValueError):
            self.web.act("b1", "read", "humain")
        again = self.web.act("b1", "stop", "humain")
        self.assertTrue(again["stopped"])
        self.assertEqual(sum(1 for step in again["steps"] if step["action"] == "arrêter"), 1)
        handed = self.web.act("b1", "hand", "humain")
        self.assertEqual(handed["control"], "bot")
        self.assertFalse(handed["stopped"])
        self.web.act("b1", "open", "bot", url="https://example.com/")
        self.web.act("b1", "follow", "bot", link="1")
        self.assertEqual(self.web.view("b1")["title"], "Suite")

    def test_a_search_challenge_falls_back_to_wikipedia(self):
        class Challenge(Fetch):
            def __call__(self, url, method, body):
                self.urls.append((method, url))
                if "duckduckgo" in url:
                    html = "<html><title>DuckDuckGo</title><body><p>Unfortunately, bots use DuckDuckGo too. Please complete the following challenge.</p></body></html>"
                    return 200, "", "text/html", html.encode()
                if "wikipedia" in url:
                    return 200, "", "text/html", RESULTS.encode()
                return 200, "", "text/html", b"<html><title>Autre</title></html>"

        fetch = Challenge()
        session = web(self.root / "other", fetch)
        found = session.act("b1", "search", "bot", query="exemple")
        self.assertEqual(found["title"], "Résultats")
        self.assertTrue(any("wikipedia.org" in url for _method, url in fetch.urls))
        self.assertNotIn("challenge", found["readable"].lower())

    def test_a_redirect_to_a_private_address_stops(self):
        with self.assertRaises(ValueError):
            self.web.act("b1", "open", "bot", url="https://example.com/redir")
        self.assertNotIn("127.0.0.1", json.dumps(self.web.view("b1")))
        self.assertTrue(all("127.0.0.1" not in url for _method, url in self.fetch.urls))

    def test_public_url_hides_tokens(self):
        shown = public_url("https://example.com/a?q=chat&token=" + SECRET + "#secret")
        self.assertIn("q=chat", shown)
        self.assertNotIn(SECRET, shown)
        self.assertNotIn("#", shown)
        step = describe_step("web_fill", {"field": "2", "value": PASSWORD}, "Champ rempli.", 0.2)
        self.assertNotIn(PASSWORD, json.dumps(step))
        self.assertEqual(step["title"], "Champ rempli")
        addressed = describe_step("web_open", {"url": "https://example.com/?token=" + SECRET}, "ok", 0.1)
        self.assertNotIn(SECRET, json.dumps(addressed))


class BotBrowseTests(unittest.TestCase):
    def test_the_model_uses_the_session_and_stops_when_the_human_has_the_hand(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = home / "config.json"
            config.write_text(json.dumps({
                "name": "AlwaysBot",
                "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
            }), encoding="utf-8")
            bot = Bot(config, home)
            fetch = Fetch()
            bot.web._fetch = fetch
            bot.web._resolve = resolve
            self.assertIn("web_open", TOOL_GUIDE)
            rounds = [
                [{"id": "1", "type": "function", "function": {"name": "web_open", "arguments": json.dumps({"url": "https://example.com/"})}}],
                [{"id": "2", "type": "function", "function": {"name": "web_fill", "arguments": json.dumps({"field": "2", "value": PASSWORD})}}],
            ]

            def post(base_url, api_key, model, messages, tools=None):
                post.seen.append(messages)
                if post.phase == "first":
                    if rounds:
                        return {"role": "assistant", "content": "", "tool_calls": rounds.pop(0)}
                    post.phase = "answer"
                    return {"role": "assistant", "content": "page lue"}
                if post.phase == "answer":
                    post.phase = "blocked"
                    return {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "3", "type": "function", "function": {"name": "web_open", "arguments": json.dumps({"url": "https://example.com/suite"})}},
                    ]}
                return {"role": "assistant", "content": "j'attends"}

            post.seen = []
            post.phase = "first"
            bot._post = post
            reply = bot.chat("ouvre la page", agent_id="b1", history=[])
            self.assertEqual(reply, "page lue")
            self.assertEqual([step["tool"] for step in reply.steps], ["web_open", "web_fill"])
            self.assertNotIn(PASSWORD, json.dumps(reply.steps))
            tool_text = "\n".join(message["content"] for message in post.seen[-1] if message.get("role") == "tool")
            self.assertNotIn(PASSWORD, tool_text)
            self.assertNotIn(SECRET, tool_text)
            bot.web.act("b1", "take", "humain")
            blocked = bot.chat("encore", agent_id="b1", history=[])
            self.assertEqual(blocked, "j'attends")
            self.assertFalse(blocked.steps[-1]["ok"])
            told = "\n".join(message["content"] for message in post.seen[-1] if message.get("role") == "tool")
            self.assertIn("pris la main", told)
            disk = (home / "agents" / "b1" / "web" / "session.json").read_text(encoding="utf-8")
            self.assertNotIn(PASSWORD, disk)
            self.assertNotIn(SECRET, disk)


class WebHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
        }), encoding="utf-8")
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
        self.fetch = Fetch()
        bot.web._fetch = self.fetch
        bot.web._resolve = resolve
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
        self.cookies = {"owner": "", "guest": ""}
        self.call("/v1/me")
        self.call("/v1/me", who="guest", headers={"Tailscale-User-Login": "huuchihoang@gmail.com"})
        self.home = home

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None, who="owner", headers=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json", "Cookie": self.cookies[who]}
        head.update(headers or {})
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

    def bot_id(self):
        return self.call("/v1/studio")["bots"][0]["id"]

    def test_only_the_owner_sees_and_every_action_works(self):
        bot_id = self.bot_id()
        stranger = self.call("/v1/bots/web?id=" + bot_id, who="guest")
        self.assertEqual(stranger["_status"], 403)
        self.assertEqual(self.call("/v1/bots/web", {"id": bot_id, "action": "take"}, who="guest")["_status"], 403)
        missing = self.call("/v1/bots/web?id=" + bot_id, headers={"Cookie": "alwaysbot=faux"})
        self.assertEqual(missing["_status"], 401)
        self.assertEqual(self.call("/v1/bots/web?id=absent")["_status"], 404)
        view = self.call("/v1/bots/web?id=" + bot_id)
        self.assertEqual(view["_status"], 200)
        self.assertEqual(view["backend"], "lecture")
        self.assertIn("navigateur graphique", view["limits"])
        self.assertEqual(view["control"], "bot")
        refused = self.call("/v1/bots/web", {"id": bot_id, "action": "open", "url": "https://example.com/"})
        self.assertEqual(refused["_status"], 400)
        self.assertIn("main", refused["error"])
        taken = self.call("/v1/bots/web", {"id": bot_id, "action": "take"})
        self.assertEqual(taken["control"], "humain")
        opened = self.call("/v1/bots/web", {"id": bot_id, "action": "open", "url": "https://example.com/"})
        self.assertEqual(opened["_status"], 200)
        self.assertEqual(opened["title"], "Exemple")
        self.assertNotIn(SECRET, json.dumps(opened))
        followed = self.call("/v1/bots/web", {"id": bot_id, "action": "follow", "link": "1"})
        self.assertEqual(followed["title"], "Suite")
        self.call("/v1/bots/web", {"id": bot_id, "action": "open", "url": "https://example.com/"})
        filled = self.call("/v1/bots/web", {"id": bot_id, "action": "fill", "field": "1", "value": "bonjour"})
        self.assertEqual(filled["_status"], 200)
        self.assertNotIn(SECRET, json.dumps(filled))
        found = self.call("/v1/bots/web", {"id": bot_id, "action": "search", "query": "toujours"})
        self.assertEqual(found["steps"][-1]["action"], "chercher")
        self.assertTrue(any(url.startswith(SEARCH_URL) for _method, url in self.fetch.urls))
        read = self.call("/v1/bots/web", {"id": bot_id, "action": "read"})
        self.assertEqual(read["_status"], 200)
        corrected = self.call("/v1/bots/web", {"id": bot_id, "action": "correct", "url": "https://example.com/suite"})
        self.assertEqual(corrected["title"], "Suite")
        stopped = self.call("/v1/bots/web", {"id": bot_id, "action": "stop"})
        self.assertTrue(stopped["stopped"])
        handed = self.call("/v1/bots/web", {"id": bot_id, "action": "hand"})
        self.assertEqual(handed["control"], "bot")
        self.assertFalse(handed["stopped"])
        disk = (self.home / "agents" / bot_id / "web" / "session.json").read_text(encoding="utf-8")
        self.assertNotIn(SECRET, disk)

    def test_the_page_offers_the_controls(self):
        page = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8")
        self.assertIn('id="web"', page)
        self.assertIn("openWeb(bot.id)", page)
        for label in ("Prendre la main", "Rendre la main au bot", "Arrêter", "Corriger", "Ouvrir", "Chercher", "Suivre", "Remplir", "Relire"):
            self.assertIn(label, page)

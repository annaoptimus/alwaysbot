"""Les machines se déclarent, et une machine éteinte ne bloque pas les autres."""

import argparse
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.hosts import Pool


class DeclarationTests(unittest.TestCase):
    def test_a_machine_declares_and_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json")
            pool.declare("spark", ["gpu"], now=1000)
            first = pool.view(now=1000)["machines"][0]
            self.assertEqual(first["name"], "spark")
            self.assertEqual(first["offers"], ["gpu"])
            self.assertEqual(first["last_seen"], 1000)
            self.assertTrue(first["on"])
            pool.declare("spark", now=1050)  # heartbeat keeps what it offers
            again = pool.view(now=1050)["machines"]
            self.assertEqual(len(again), 1)
            self.assertEqual(again[0]["last_seen"], 1050)
            self.assertEqual(again[0]["offers"], ["gpu"])

    def test_a_stale_machine_is_off_with_a_reason_and_comes_back_when_it_declares(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json", stale_after=90)
            pool.declare("ugreen", ["disk"], now=1000)
            self.assertTrue(pool.view(now=1080)["machines"][0]["on"])
            stale = pool.view(now=1100)["machines"][0]
            self.assertFalse(stale["on"])
            self.assertEqual(stale["reason"], "pas de réponse")
            self.assertEqual(pool.problems(now=1100), [{"name": "ugreen", "reason": "pas de réponse"}])
            pool.declare("ugreen", now=1110)
            self.assertTrue(pool.view(now=1110)["machines"][0]["on"])
            self.assertEqual(pool.problems(now=1110), [])

    def test_an_off_machine_does_not_block_another_healthy_machine(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json", stale_after=90)
            pool.declare("spark-1", ["gpu"], now=1000)
            pool.declare("spark-2", ["gpu"], now=1000)
            pool.declare("pc", ["light"], now=1000)
            first = pool.choose("gpu", now=1000)["name"]
            # spark-1 stops declaring; spark-2 keeps declaring
            pool.declare("spark-2", now=1200)
            pool.declare("pc", now=1200)
            chosen = pool.choose("gpu", now=1200)
            self.assertIsNotNone(chosen)
            self.assertNotEqual(chosen["name"], first)
            self.assertEqual(chosen["name"], "spark-2" if first == "spark-1" else "spark-1")
            self.assertEqual(pool.choose("light", now=1200)["name"], "pc")

    def test_when_no_machine_can_do_the_work_the_task_waits(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json", stale_after=90)
            pool.declare("spark", ["gpu"], now=1000)
            pool.declare("pc", ["light"], now=1200)
            self.assertIsNone(pool.choose("gpu", now=1200))  # waits, no failure
            self.assertEqual(pool.choose("light", now=1200)["name"], "pc")

    def test_healthy_machines_share_the_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json")
            pool.declare("spark-1", ["gpu"])
            pool.declare("spark-2", ["gpu"])
            served = []
            for _ in range(4):
                name = pool.choose("gpu")["name"]
                served.append(name)
                pool.claim(name)
                pool.release(name)
            self.assertEqual(set(served), {"spark-1", "spark-2"})

    def test_bad_names_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json")
            for bad in ("", "   ", "x" * 61, "<script>"):
                with self.assertRaises(ValueError):
                    pool.declare(bad)


class MachinesHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
        }), encoding="utf-8")
        self.home = home
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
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
        self.owner = self.login_local()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def raw(self, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json"}
        head.update(headers or {})
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        cookie = (res.headers.get("Set-Cookie") or "").split(";", 1)[0]
        payload = json.loads(res.read().decode("utf-8"))
        payload["_status"] = res.status if hasattr(res, "status") else res.code
        return payload, cookie

    def login_local(self):
        _payload, cookie = self.raw("/v1/me")
        return cookie

    def call(self, path, body=None, cookie=None):
        return self.raw(path, body, {"Cookie": self.owner if cookie is None else cookie})[0]

    def machines(self):
        return {m["name"]: m for m in self.call("/v1/hosts")["machines"]}

    def test_this_machine_declares_itself_at_startup(self):
        machines = self.machines()
        mine = [m for m in machines.values() if m["self"]]
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["on"])
        self.assertIsNotNone(mine[0]["last_seen"])
        self.assertLess(time.time() - mine[0]["last_seen"], 60)
        self.assertTrue(mine[0]["offers"])
        self.assertTrue((self.home / "hosts.json").exists())

    def test_owner_can_declare_this_machine_again(self):
        before = next(m for m in self.machines().values() if m["self"])
        time.sleep(0.05)
        result = self.call("/v1/hosts/declare", {})
        self.assertEqual(result["_status"], 200)
        after = next(m for m in self.machines().values() if m["self"])
        self.assertGreaterEqual(after["last_seen"], before["last_seen"])

    def test_an_authorized_machine_declares_and_refreshes_with_its_session(self):
        login, cookie = self.raw("/v1/login", {"email": "annaoptimusgg@gmail.com", "password": "motdepasse-long"})
        self.assertEqual(login["_status"], 200)
        token = cookie.split("=", 1)[1]
        declared = self.raw("/v1/hosts/declare", {"name": "ugreen", "offers": ["disk"]}, {"Authorization": "Bearer " + token})[0]
        self.assertEqual(declared["_status"], 200)
        first = self.machines()["ugreen"]
        self.assertTrue(first["on"])
        self.assertEqual(first["offers"], ["disk"])
        time.sleep(0.05)
        refreshed = self.raw("/v1/hosts/declare", {"name": "ugreen"}, {"Cookie": cookie})[0]
        self.assertEqual(refreshed["_status"], 200)
        self.assertGreater(self.machines()["ugreen"]["last_seen"], first["last_seen"])

    def test_unauthorized_declaration_is_refused(self):
        for headers in ({}, {"Authorization": "Bearer faux-jeton"}, {"Cookie": "alwaysbot=faux"}):
            refused = self.raw("/v1/hosts/declare", {"name": "intrus", "offers": ["gpu"]}, headers)[0]
            self.assertEqual(refused["_status"], 401, headers)
        self.assertNotIn("intrus", self.machines())
        # An invited person is signed in but is not the owner: a machine needs the owner's authorization.
        _payload, guest = self.raw("/v1/me", headers={"Tailscale-User-Login": "huuchihoang@gmail.com"})
        refused = self.call("/v1/hosts/declare", {"name": "intrus"}, cookie=guest)
        self.assertEqual(refused["_status"], 403)
        self.assertEqual(self.call("/v1/hosts", cookie=guest)["_status"], 403)
        self.assertNotIn("intrus", self.machines())
        self.assertEqual(self.raw("/v1/hosts")[0]["_status"], 401)

    def test_a_machine_that_stopped_declaring_is_shown_off_with_its_reason(self):
        self.call("/v1/hosts/declare", {"name": "anna-raspberry", "offers": ["light", "sms"]})
        data = json.loads((self.home / "hosts.json").read_text(encoding="utf-8"))
        for host in data["hosts"]:
            if host["name"] == "anna-raspberry":
                host["last_seen"] = time.time() - 3600
        (self.home / "hosts.json").write_text(json.dumps(data), encoding="utf-8")
        machines = self.machines()
        self.assertFalse(machines["anna-raspberry"]["on"])
        self.assertEqual(machines["anna-raspberry"]["reason"], "pas de réponse")
        mine = next(m for m in machines.values() if m["self"])
        self.assertTrue(mine["on"])  # the off machine does not block this one
        pool = Pool(self.home / "hosts.json")
        self.assertEqual(pool.choose("light")["name"], mine["name"])

    def test_the_page_has_the_machines_entry(self):
        page = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8")
        self.assertIn('id="open-machines"', page)
        self.assertIn("Déclarer cette machine", page)
        self.assertIn("Actualiser", page)


if __name__ == "__main__":
    unittest.main()

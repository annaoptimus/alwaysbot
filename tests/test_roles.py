"""Roles Owner, Manager, Collaborator: the manager invites, nobody rejects the owner."""

import argparse
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.studio import OWNER, Studio


def _setup():
    tmp = tempfile.TemporaryDirectory()
    studio = Studio(Path(tmp.name) / "studio.json")
    project = studio.add_project("Cabinet")
    bot = studio.add_bot("Accueil", "Cabinet")
    return tmp, studio, project, bot


def _roles(studio, actor=OWNER):
    return {m["id"]: m["role"] for m in studio.view(actor)["projects"][0]["members"]}


class RolesStudioTests(unittest.TestCase):
    def test_manager_invites_and_collaborator_cannot(self):
        tmp, studio, project, _bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "Marc")
            studio.invite(project["id"], OWNER, "Lea")
            studio.set_member_role(project["id"], OWNER, "marc", "manager")
            invited = studio.invite(project["id"], "marc", "Nina")
            self.assertEqual(invited["status"], "invité")
            self.assertTrue(invited.get("invite_token"))
            self.assertIn("nina", [m["id"] for m in studio.view(OWNER)["projects"][0]["members"]])
            with self.assertRaises(PermissionError):
                studio.invite(project["id"], "lea", "autre")
            with self.assertRaises(PermissionError):
                studio.invite(project["id"], "intrus", "autre")
            self.assertEqual(studio.view("marc")["projects"][0]["mine"], "manager")
            self.assertEqual(studio.view("lea")["projects"][0]["mine"], "collaborator")

    def test_manager_sees_invitation_links_collaborator_does_not(self):
        tmp, studio, project, _bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "Marc")
            studio.invite(project["id"], OWNER, "Lea")
            studio.set_member_role(project["id"], OWNER, "marc", "manager")
            studio.invite(project["id"], "marc", "Nina")
            manager_view = studio.view("marc")["projects"][0]["members"]
            self.assertTrue(next(m for m in manager_view if m["id"] == "nina").get("invite_token"))
            self.assertFalse(any(m.get("invite_token") for m in studio.view("lea")["projects"][0]["members"]))
            self.assertFalse(any(m.get("invite_token") for m in studio.view("nina")["projects"][0]["members"]))

    def test_nobody_rejects_the_owner(self):
        tmp, studio, project, _bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "Marc")
            studio.invite(project["id"], OWNER, "Lea")
            studio.set_member_role(project["id"], OWNER, "marc", "manager")
            for actor in (OWNER, "marc", "lea", "intrus"):
                with self.assertRaises(PermissionError, msg=actor):
                    studio.remove_member(project["id"], actor, OWNER)
            # The owner stored under their email, and an owner alias, stay protected too.
            with self.assertRaises(PermissionError):
                studio.remove_member(project["id"], "marc", "owner")
            self.assertEqual([m["id"] for m in studio.view()["projects"][0]["members"]], [OWNER, "marc", "lea"])

    def test_rejection_stays_with_the_owner(self):
        tmp, studio, project, _bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "Marc")
            studio.invite(project["id"], OWNER, "Lea")
            studio.invite(project["id"], OWNER, "Paul")
            studio.set_member_role(project["id"], OWNER, "marc", "manager")
            studio.set_member_role(project["id"], OWNER, "paul", "manager")
            for target in ("lea", "paul", "marc"):
                with self.assertRaises(PermissionError):
                    studio.remove_member(project["id"], "marc", target)
            with self.assertRaises(PermissionError):
                studio.remove_member(project["id"], "lea", "marc")
            studio.remove_member(project["id"], OWNER, "lea")
            studio.remove_member(project["id"], OWNER, "marc")
            self.assertEqual([m["id"] for m in studio.view()["projects"][0]["members"]], [OWNER, "paul"])

    def test_role_change_is_owner_only_and_nobody_escalates(self):
        tmp, studio, project, _bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "Marc")
            studio.invite(project["id"], OWNER, "Lea")
            with self.assertRaises(PermissionError):
                studio.set_member_role(project["id"], "lea", "lea", "manager")
            studio.set_member_role(project["id"], OWNER, "marc", "manager")
            with self.assertRaises(PermissionError):
                studio.set_member_role(project["id"], "marc", "lea", "manager")
            with self.assertRaises(PermissionError):
                studio.set_member_role(project["id"], "marc", "marc", "collaborator")
            for actor in (OWNER, "marc", "lea"):
                with self.assertRaises(PermissionError):
                    studio.set_member_role(project["id"], actor, OWNER, "collaborator")
            with self.assertRaises(ValueError):
                studio.set_member_role(project["id"], OWNER, "lea", "owner")
            with self.assertRaises(LookupError):
                studio.set_member_role(project["id"], OWNER, "inconnu", "manager")
            self.assertEqual(_roles(studio), {OWNER: "owner", "marc": "manager", "lea": "collaborator"})
            studio.set_member_role(project["id"], OWNER, "marc", "collaborator")
            self.assertEqual(_roles(studio)["marc"], "collaborator")
            with self.assertRaises(PermissionError):
                studio.invite(project["id"], "marc", "Nina")

    def test_old_member_data_still_works(self):
        tmp, studio, project, bot = _setup()
        with tmp:
            luan = studio.invite(project["id"], OWNER, "Luan")
            session = studio.open_invite_session(luan["invite_token"])
            chat = studio.open_chat(bot["id"], project["id"], "luan")
            data = json.loads(studio.path.read_text(encoding="utf-8"))
            self.assertEqual(data["projects"][0]["members"][1]["role"], "member")
            again = Studio(studio.path)
            self.assertEqual(again.invite_session_member(session), "luan")
            self.assertEqual(again.invite_member(luan["invite_token"]), "luan")
            self.assertTrue(again.can_access_chat(chat["id"], "luan"))
            self.assertEqual(again.view("luan")["projects"][0]["mine"], "collaborator")
            self.assertEqual(_roles(again), {OWNER: "owner", "luan": "collaborator"})
            self.assertEqual(again.room_view(project["id"], "luan")["members"][1]["role"], "collaborator")
            with self.assertRaises(PermissionError):
                again.invite(project["id"], "luan", "autre")
            # Stored as "member", the person can still be made manager, then collaborator again.
            again.set_member_role(project["id"], OWNER, "luan", "manager")
            again.invite(project["id"], "luan", "Nina")
            again.set_member_role(project["id"], OWNER, "luan", "member")
            self.assertEqual(_roles(again)["luan"], "collaborator")
            self.assertEqual(again.invite_session_member(session), "luan")


class RolesHttpTests(unittest.TestCase):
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

    def join(self, who, pid, name):
        invited = self.call(who, "/v1/projects/invite", {"project": pid, "who": name})
        self.assertEqual(invited["_status"], 200, invited)
        token = invited["member"]["invite_token"]
        self.assertEqual(self.call(name.lower(), "/v1/invite/accept", {"token": token})["_status"], 200)
        return invited

    def test_roles_over_http(self):
        pid = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]["id"]
        self.join("owner", pid, "Marc")
        self.join("owner", pid, "Lea")
        # Before being made manager, Marc is a collaborator and cannot invite.
        self.assertEqual(self.call("marc", "/v1/projects/invite", {"project": pid, "who": "Nina"})["_status"], 403)
        self.assertEqual(self.call("marc", "/v1/projects/members/role", {"project": pid, "member": "marc", "role": "manager"})["_status"], 403)
        changed = self.call("owner", "/v1/projects/members/role", {"project": pid, "member": "marc", "role": "manager"})
        self.assertEqual(changed["_status"], 200)
        self.assertEqual(changed["member"]["role"], "manager")
        self.assertEqual(self.call("marc", "/v1/studio")["projects"][0]["mine"], "manager")
        self.join("marc", pid, "Nina")
        self.assertEqual(self.call("lea", "/v1/projects/invite", {"project": pid, "who": "Autre"})["_status"], 403)
        self.assertEqual(self.call("lea", "/v1/projects/members/role", {"project": pid, "member": "lea", "role": "manager"})["_status"], 403)
        self.assertEqual(self.call("marc", "/v1/projects/members/role", {"project": pid, "member": "lea", "role": "manager"})["_status"], 403)
        self.assertEqual(self.call("owner", "/v1/projects/members/role", {"project": pid, "member": "lea", "role": "owner"})["_status"], 400)
        self.assertEqual(self.call("owner", "/v1/projects/members/role", {"project": pid, "member": "owner", "role": "collaborator"})["_status"], 403)
        for who in ("owner", "marc", "lea", "nina"):
            self.assertEqual(self.call(who, "/v1/projects/members/remove", {"project": pid, "member": "owner"})["_status"], 403, who)
        self.assertEqual(self.call("marc", "/v1/projects/members/remove", {"project": pid, "member": "lea"})["_status"], 403)
        members = self.call("owner", "/v1/studio")["projects"][0]["members"]
        self.assertEqual({m["id"]: m["role"] for m in members}, {"owner": "owner", "marc": "manager", "lea": "collaborator", "nina": "collaborator"})
        self.assertEqual(self.call("owner", "/v1/projects/members/remove", {"project": pid, "member": "lea"})["_status"], 200)
        self.assertEqual(self.call("lea", "/v1/studio")["_status"], 401)


if __name__ == "__main__":
    unittest.main()

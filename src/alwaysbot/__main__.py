"""CLI: health, remember, chat once, or a tiny HTTP server."""

from __future__ import annotations

import argparse
from datetime import datetime
import html
import json
import os
import secrets
import threading
import time
from urllib.parse import parse_qs, unquote
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alwaysbot.auth import Gate, identity_email
from alwaysbot.backup import BackupError, auto_enabled, backup_now, default_dest, list_backups, maybe_regular, restore
from alwaysbot.bot import Bot
from alwaysbot.config import load_env_file
from alwaysbot.connectors import (
    GOOGLE_SERVICES,
    SLACK_SCOPES,
    Connectors,
    email_from_id_token,
    exchange_google_code,
    exchange_slack_code,
    github_login,
    google_auth_url,
    scope_granted,
    slack_auth_url,
)
from alwaysbot.hosts import Pool, local_name
from alwaysbot.inbox import Inbox
from alwaysbot.offline import Offline
from alwaysbot.project_files import ProjectFiles
from alwaysbot.records import Records, RecordsError, as_bool
from alwaysbot.projects import Board
from alwaysbot.routines import BRUSSELS as ROUTINE_TZ, Routines
from alwaysbot.provider import ProviderError
from alwaysbot.studio import OWNER, Studio
from alwaysbot.vault import absorb_env, check_name

PAGE = Path(__file__).with_name("page.html").read_text(encoding="utf-8")
SW = """/* AlwaysBot notifications. No push server: the page asks this worker to show a reply
   while the page is open, even in a background tab. Clicking opens that conversation. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const target = data.url || "/";
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: "window", includeUncontrolled: true});
    for (const client of windows) {
      try {
        await client.focus();
        client.postMessage({type: "alwaysbot-open", kind: data.kind || "", id: data.id || ""});
        return;
      } catch (error) { /* try the next window */ }
    }
    await self.clients.openWindow(target);
  })());
});
"""


def _bot(args) -> Bot:
    return Bot(Path(args.config), Path(args.home))


def _serve(bot: Bot, host: str, port: int) -> None:
    inbox = Inbox(bot.home / "inbox.json")
    board = Board(bot.home / "board.json")
    offline = Offline(bot.home / "offline.json")
    users = Path(__file__).resolve().parents[2] / "configs" / "users.json"
    gate = Gate(users, bot.home / "auth.json")
    owner_emails = ("annaoptimusgg@gmail.com",) + tuple(
        item.strip() for item in os.environ.get("ALWAYSBOT_OWNER_EMAILS", "").split(",") if item.strip()
    )
    studio = Studio(bot.home / "studio.json", owner_aliases=owner_emails)
    connectors = Connectors(bot.home / "connectors.json")
    project_files = ProjectFiles(bot.home / "projects")
    routines = Routines(bot.home / "routines.json")
    # Les machines se déclarent : this machine declares itself when AlwaysBot starts, then keeps declaring.
    pool = Pool(bot.home / "hosts.json")
    try:
        pool.declare_self(local_name(bot.home))
    except (OSError, ValueError):
        pass
    heartbeat_every = max(5.0, pool.stale_after / 3)

    def keep_declaring() -> None:
        while True:
            time.sleep(heartbeat_every)
            try:
                if pool.self_name:
                    pool.declare_self(pool.self_name)
            except Exception:
                pass

    threading.Thread(target=keep_declaring, daemon=True).start()
    oauth_pending: dict[str, tuple[str, str]] = {}

    def note_spend(bot_id: str, reply, actor: str = "") -> None:
        """Count the tokens of a reply toward the bot that wrote it, and keep it in the journal."""
        try:
            studio.record_spend(
                bot_id,
                getattr(reply, "usage", None),
                model=str(getattr(reply, "model", "") or ""),
                actor=actor,
            )
        except Exception:
            pass  # counting must never lose a reply

    def note_send(actor: str, chat_id: str, via: str, chars: int = 0) -> None:
        """A direct send or a draft sent after validation. The text itself is not kept."""
        try:
            studio.note_send(actor, chat_id, via, chars)
        except Exception:
            pass

    improve_lock = threading.Lock()

    IMPROVE_NOTE = (
        "Tu es de nouveau en ligne. Cette question a reçu une première réponse, donnée sur l'appareil sans toi. "
        "Donne maintenant la meilleure réponse possible à la question, en tenant compte de la discussion.\n\n"
        "Première réponse, donnée sur l'appareil :\n"
    )

    def improve_pending() -> None:
        """Back online: the online model answers again the questions answered on the device (mode « improve »)."""
        if not improve_lock.acquire(blocking=False):
            return
        try:
            for item in offline.take_to_improve():
                thread = str(item.get("thread") or "")
                if studio.chat_paused(thread):
                    offline.release(item["id"])  # the bot is paused: improved later, on resume
                    continue
                history = studio.held_context(thread, item["id"]) if studio.chat(thread) is not None else None
                question = item["text"]
                if item.get("local_reply"):
                    question = IMPROVE_NOTE + str(item["local_reply"]) + "\n\nQuestion :\n" + item["text"]
                try:
                    cloud = bot.chat(question, studio.bot_brief(thread), history, agent_id=studio.bot_of_chat(thread))
                    note_spend(studio.bot_of_chat(thread), cloud, str((studio.chat(thread) or {}).get("member") or ""))
                except ProviderError:
                    offline.release(item["id"])
                    continue
                except Exception:
                    offline.release(item["id"])
                    continue
                if studio.chat_paused(thread):
                    offline.release(item["id"])
                    continue
                offline.finish_improvement(item["id"], cloud)
                if studio.chat(thread) is not None:
                    studio.apply_improvement(thread, item["id"], str(cloud), getattr(cloud, "model", ""))
        finally:
            improve_lock.release()

    def kick_improve() -> None:
        threading.Thread(target=improve_pending, daemon=True).start()

    BATCH_NOTE = (
        "L'utilisateur a envoyé plusieurs messages avant ta réponse. "
        "Réponds une seule fois, en tenant compte de tous ces messages, dans l'ordre."
    )

    def batch_text(texts: list[str]) -> str:
        if len(texts) == 1:
            return texts[0]
        parts = [BATCH_NOTE]
        for index, text in enumerate(texts, 1):
            parts.append("Message " + str(index) + " :\n" + text)
        return "\n\n".join(parts)

    def answer_queue(chat_id: str) -> None:
        """Answer the waiting messages of one discussion together, with a single reply.

        Messages that arrive while the model is answering join the same batch:
        the reply in progress is dropped and the model is asked again with all of them.
        """
        try:
            _answer_queue(chat_id)
        except Exception as exc:
            # Escaped the handler: the generation died. That is a failure, signaled at once.
            try:
                studio.fail_batch(chat_id, str(exc) or exc.__class__.__name__, kind="exception", immediate=True)
            except Exception:
                pass

    def _answer_queue(chat_id: str) -> None:
        while True:
            if studio.chat_paused(chat_id):
                studio.unclaim(chat_id)  # paused: the messages stay waiting until the resume
                return
            history, texts = studio.batch(chat_id)
            if not texts:
                studio.unclaim(chat_id)  # nothing to answer: don't leave the discussion marked busy
                return
            brief = studio.bot_brief(chat_id)
            try:
                reply = bot.chat(batch_text(texts), brief, history, agent_id=studio.bot_of_chat(chat_id))
                note_spend(studio.bot_of_chat(chat_id), reply, str((studio.chat(chat_id) or {}).get("member") or ""))
            except ProviderError as exc:
                if studio.chat_paused(chat_id):
                    studio.unclaim(chat_id)
                    return
                _history, latest = studio.batch(chat_id)
                if len(latest) != len(texts):
                    continue
                studio.fail_batch(chat_id, str(exc), kind="model")
                return
            except Exception as exc:  # keep the messages, show what happened
                studio.fail_batch(chat_id, str(exc) or exc.__class__.__name__, kind="exception")
                return
            if studio.chat_paused(chat_id):
                studio.unclaim(chat_id)  # paused while answering: this reply is not written
                return
            if studio.finish_batch(chat_id, len(texts), reply, getattr(reply, "model", ""), steps=getattr(reply, "steps", None)):
                inbox.touch(chat_id, texts[-1][:80], int(time.time()))
                improve_pending()
                return

    def kick(chat_id: str) -> None:
        if studio.claim(chat_id):
            threading.Thread(target=answer_queue, args=(chat_id,), daemon=True).start()

    for waiting_chat in studio.release_stale():
        kick(waiting_chat)

    room_lock = threading.Lock()
    room_running: set[tuple[str, str]] = set()

    def answer_room(project_id: str, root_id: str) -> None:
        """Answer the mentions waiting in one thread of a project room, one after the other."""
        key = (project_id, root_id)
        with room_lock:
            if key in room_running:
                return
            room_running.add(key)
        try:
            while True:
                job = studio.room_claim(project_id, root_id)
                if job is None:
                    return
                try:
                    brief, history, question = studio.room_context(project_id, root_id, job)
                    reply = bot.chat(question, brief, history, agent_id=str(job.get("bot_id") or ""))
                    note_spend(str(job.get("bot_id") or ""), reply, str(job.get("author") or ""))
                    if studio.bot_paused(str(job.get("bot_id") or "")):
                        studio.room_hold(project_id, root_id, job)  # paused while answering: not written
                        continue
                    studio.room_answer(project_id, root_id, job, str(reply), getattr(reply, "model", ""),
                                       steps=getattr(reply, "steps", None))
                except Exception as exc:  # the mention stays visible, with what went wrong
                    if studio.bot_paused(str(job.get("bot_id") or "")):
                        studio.room_hold(project_id, root_id, job)
                        continue
                    studio.room_answer(
                        project_id, root_id, job,
                        "Pas de réponse : " + (str(exc) or exc.__class__.__name__), "", error=True,
                        fault_kind="model" if isinstance(exc, ProviderError) else "exception",
                    )
        finally:
            # Checked under the same lock as the start, so a mention posted meanwhile is not lost.
            with room_lock:
                room_running.discard(key)
                again = studio.room_waiting(project_id, root_id)
            if again:
                threading.Thread(target=answer_room, args=(project_id, root_id), daemon=True).start()

    def kick_room(project_id: str, roots: list[str]) -> None:
        for root_id in roots:
            threading.Thread(target=answer_room, args=(project_id, root_id), daemon=True).start()

    kick_room_waiting = studio.room_release_stale()
    for project_id, root_id in kick_room_waiting:
        kick_room(project_id, [root_id])

    # ---- Routines : heure, jour, et déclencheur. Historique de chaque passage. ----
    routine_lock = threading.Lock()
    routine_running: set[str] = set()
    routine_kicked = threading.Event()
    REASON_LABELS = {"schedule": "horaire", "trigger": "déclencheur", "manual": "lancée à la main"}

    def routine_title(routine: dict) -> str:
        return "Routine · " + str(routine.get("name") or "")

    def routine_prompt(routine: dict, reason: str, slot, payload: str) -> str:
        when = datetime.fromtimestamp(slot or time.time(), ROUTINE_TZ).strftime("%d/%m/%Y à %H:%M")
        head = (
            "Routine « " + str(routine.get("name") or "") + " » (" + REASON_LABELS.get(reason, reason) + ", " + when + ", heure de Bruxelles).\n"
            "Exécute cette consigne et réponds par le résultat, prêt à être lu."
        )
        text = head + "\n\nConsigne :\n" + str(routine.get("instruction") or "")
        if payload:
            text += "\n\nDonnées reçues par le déclencheur :\n" + payload
        return text

    def run_routine(routine_id: str, reason: str, slot=None, payload: str = "") -> dict:
        """Run one routine once and record the passage in its history."""
        routine = routines.get(routine_id)
        bot_id = str(routine.get("bot_id") or "")
        if not studio.has_bot(bot_id):
            return routines.skip_run(routine_id, reason, "skipped", "Le bot de cette routine n'existe plus.", slot)
        if not routine.get("enabled") and reason != "manual":
            return routines.skip_run(routine_id, reason, "skipped", "La routine est désactivée.", slot)
        with routine_lock:
            busy = routine_id in routine_running
            if not busy:
                routine_running.add(routine_id)
        if busy:
            return routines.skip_run(routine_id, reason, "skipped", "Le passage précédent n'était pas terminé.", slot)
        try:
            if studio.bot_paused(bot_id):
                return routines.skip_run(routine_id, reason, "paused", "Le bot est en pause d'urgence : la routine n'a pas tourné.", slot)
            run = routines.start_run(routine_id, reason, slot)
            chat_id = ""
            try:
                chat_id = studio.routine_chat(bot_id, str(routine.get("chat_id") or ""), routine_title(routine))
                routines.set_chat(routine_id, chat_id)
                prompt = routine_prompt(routine, reason, slot, payload)
                # Fresh context: each passage starts from the routine's own consigne, not from earlier passages.
                reply = bot.chat(prompt, studio.bot_brief(chat_id), [], agent_id=bot_id)
                note_spend(bot_id, reply, OWNER)
                if studio.bot_paused(bot_id):
                    return routines.finish_run(run["id"], "paused", error="Le bot a été mis en pause pendant le passage : le résultat n'a pas été écrit.", chat_id=chat_id) or run
                as_draft = studio.send_mode(OWNER) == "draft"
                studio.post_routine(chat_id, prompt, str(reply), getattr(reply, "model", ""), draft=as_draft,
                                    steps=getattr(reply, "steps", None))
                if not as_draft:
                    inbox.touch(chat_id, ("Routine · " + str(reply))[:80], int(time.time()))
                return routines.finish_run(run["id"], "draft" if as_draft else "ok", result=str(reply), chat_id=chat_id,
                                           model=getattr(reply, "model", "")) or run
            except Exception as exc:
                error = str(exc) or exc.__class__.__name__
                if chat_id:
                    try:
                        studio.post_routine(
                            chat_id, routine_prompt(routine, reason, slot, payload),
                            "La routine n'a pas pu répondre : " + error, error=True,
                            fault_kind="model" if isinstance(exc, ProviderError) else "exception",
                        )
                    except Exception:
                        pass
                return routines.finish_run(run["id"], "error", error=error, chat_id=chat_id) or run
        finally:
            with routine_lock:
                routine_running.discard(routine_id)

    def launch_routine(routine_id: str, reason: str, slot=None, payload: str = "") -> None:
        threading.Thread(target=run_routine, args=(routine_id, reason, slot, payload), daemon=True).start()

    def routine_scheduler() -> None:
        """Every few seconds, run the routines whose time has come. Claimed slots are kept on disk."""
        while True:
            try:
                for routine_id, slot in routines.due():
                    launch_routine(routine_id, "schedule", slot)
            except Exception:
                pass
            routine_kicked.wait(15)
            routine_kicked.clear()

    routines.recover()
    threading.Thread(target=routine_scheduler, daemon=True).start()

    def resume_repairs() -> None:
        """A repair freed waiting messages: another turn answers them, without losing them."""
        for item in studio.drain_restarts():
            for chat_id in item.get("chats") or []:
                kick(chat_id)
            for project_id, root_id in item.get("rooms") or []:
                kick_room(project_id, [root_id])

    def watch_bots() -> None:
        """Notice a stuck or inconsistent bot, then let a healthy bot restart it. A pause is not a failure."""
        while True:
            time.sleep(10)
            try:
                studio.diagnose()
                resume_repairs()
            except Exception:
                pass

    threading.Thread(target=watch_bots, daemon=True).start()

    backup_dest = default_dest()

    def backup_scheduler() -> None:
        """Once a day, if the data changed. A temp home (the tests) does not start this."""
        while True:
            try:
                maybe_regular(bot.home, backup_dest)
            except Exception:
                pass
            time.sleep(15 * 60)

    if auto_enabled(bot.home):
        threading.Thread(target=backup_scheduler, daemon=True).start()

    def credential(name: str) -> str:
        """A secret the server may use. The value comes from the vault, then from the environment."""
        found = bot.vault.get(name)
        return found or os.environ.get(name, "")

    records = Records(
        bot.home,
        bot.vault,
        connectors,
        project_files,
        bot.coffre,
        google_app=lambda: (os.environ.get("GOOGLE_CLIENT_ID", ""), credential("GOOGLE_CLIENT_SECRET")),
    )

    def clean(text: str) -> str:
        """Mask vault secrets before a text is stored, shown, or sent on to the model."""
        return bot.vault.redact(str(text or ""))

    def offline_now(body: dict) -> bool:
        return bool(body.get("offline")) or not offline.state()["online"]

    def offline_message(text: str, chat_id: str, thread: str, actor: str = "") -> tuple[int, dict]:
        """A message sent while there is no network, handled according to the offline mode."""
        text = clean(text)
        mode = offline.mode_for(actor)
        if chat_id:
            thread = chat_id
        if mode == "ask":
            item = offline.enqueue(text, thread, actor=actor, mode=mode)
            if chat_id and studio.chat(chat_id) is not None:
                studio.add_held(chat_id, text, item["id"])
            payload = {"status": "waiting", "reply": "Message gardé. On te demandera de l'envoyer au retour du réseau."}
            if chat_id:
                payload["chat"] = studio.chat_view(chat_id)
            payload["offline"] = offline_view(actor)
            return 200, payload
        local_reply = bot.reply_local(text, studio.bot_brief(chat_id), studio.history(chat_id), agent_id=studio.bot_of_chat(chat_id))
        item = offline.enqueue(text, thread, local_reply, actor=actor, mode=mode)
        if chat_id and studio.chat(chat_id) is not None:
            studio.add_device_reply(chat_id, text, local_reply, getattr(local_reply, "model", ""), item["id"], mode == "improve")
        payload = {"status": mode, "reply": local_reply, "model": getattr(local_reply, "model", "")}
        if chat_id:
            payload["chat"] = studio.chat_view(chat_id)
        payload["offline"] = offline_view(actor)
        return 200, payload

    def offline_visible(actor: str):
        """Items of discussions this person owns. Items without a discussion stay with the owner."""
        def visible(entry: dict) -> bool:
            thread = str(entry.get("thread") or "")
            if studio.chat(thread) is not None:
                return studio.can_access_chat(thread, actor)
            return actor == OWNER and (not entry.get("actor") or entry.get("actor") == OWNER)
        return visible

    def offline_view(actor: str) -> dict:
        return offline.state(actor, offline_visible(actor))

    def _project_exists(project_id: str, actor: str = "") -> bool:
        return any(item["id"] == project_id for item in studio.view(actor)["projects"])

    def _piece_choice(actor: str, project_id: str, confidential: bool) -> tuple[int, str]:
        project_id = str(project_id or "").strip()
        if project_id and not _project_exists(project_id, actor):
            return 404, "Ce projet n'existe plus."
        if not confidential and not project_id:
            return 400, "Choisis un projet. Les pièces vont dans ses fichiers. Coche Confidentiel pour les mettre au coffre."
        return 0, ""

    def _download_name(name: str) -> str:
        import unicodedata
        from urllib.parse import quote
        plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
        ascii_name = plain.replace('"', "").replace("\\", "") or "fichier"
        return "attachment; filename=\"" + ascii_name + "\"; filename*=UTF-8''" + quote(name)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: dict, content_type: str = "application/json; charset=utf-8", headers: dict | None = None) -> None:
            if content_type.startswith("application/json"):
                raw = bot.vault.redact(json.dumps(payload, ensure_ascii=False)).encode("utf-8")
            elif isinstance(payload, bytes):
                raw = payload
            elif payload is PAGE or payload is SW:
                # The app shell is static. Secret values are masked in the data, not in this file.
                raw = str(payload).encode("utf-8")
            elif isinstance(payload, str):
                raw = bot.vault.redact(payload).encode("utf-8")
            else:
                raw = bot.vault.redact(str(payload)).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or "0")
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

        def _token(self) -> str:
            for part in (self.headers.get("Cookie") or "").split(";"):
                part = part.strip()
                if part.startswith("alwaysbot="):
                    return part.split("=", 1)[1]
            return ""

        def _me(self) -> str:
            token = self._token()
            email = gate.email_for(token)
            if email:
                return studio.identity(email)
            invited = studio.invite_session_member(token)
            if invited:
                return studio.identity(invited)
            return studio.identity("")

        GUEST_GET = (
            "/v1/studio", "/v1/search", "/v1/chats", "/v1/library/files", "/v1/projects/files", "/v1/rooms", "/v1/offline",
            # The handler still refuses a collaborator. A manager only sees invitations of their projects.
            "/v1/journal",
        )
        GUEST_POST = (
            "/v1/chats", "/v1/chats/read", "/v1/chats/unread", "/v1/chat", "/v1/items/rename", "/v1/items/pin",
            "/v1/items/star", "/v1/projects/marker", "/v1/send-mode",
            "/v1/chats/draft", "/v1/chats/draft/delete", "/v1/chats/draft/send",
            "/v1/offline/mode", "/v1/offline/back", "/v1/offline/send", "/v1/offline/drop", "/v1/offline/dismiss",
            "/v1/projects/files", "/v1/projects/files/delete", "/v1/projects/memory", "/v1/projects/memory/delete",
            "/v1/rooms", "/v1/rooms/read",
            # Managers invite; the studio refuses a collaborator.
            "/v1/projects/invite",
            # A manager may restart a down bot. The studio refuses a collaborator.
            "/v1/bots/restart",
        )

        def _guest_blocked(self, path: str, allowed: tuple) -> bool:
            """An invited person only reaches projects they belong to, not the owner's bots, mail or settings."""
            if self._me() == OWNER or path in allowed:
                return False
            self._send(403, {"error": "Réservé au propriétaire."})
            return True

        def _guard(self) -> bool:
            token = self._token()
            if gate.email_for(token) or studio.invite_session_member(token):
                return True
            self._send(401, {"error": "connexion requise"})
            return False

        def do_GET(self):  # noqa: N802
            path, _, query = self.path.partition("?")
            if path.startswith("/hooks/routines/"):
                self._routine_hook(path, query)
                return
            if path == "/":
                self._send(200, PAGE, "text/html; charset=utf-8")
                return
            if path == "/health":
                self._send(200, {"ok": True, "bot": bot.name})
                return
            if path == "/sw.js":
                # Notifications helper: shows replies and opens the conversation when clicked.
                self._send(200, SW, "text/javascript; charset=utf-8", {"Cache-Control": "no-cache"})
                return
            if path == "/oauth/google":
                params = parse_qs(query)
                state = (params.get("state") or [""])[0]
                code = (params.get("code") or [""])[0]
                verifier, service = oauth_pending.pop(state, ("", ""))
                if service not in GOOGLE_SERVICES:
                    service = "gmail"
                name = GOOGLE_SERVICES[service]["name"]
                if not code or not verifier:
                    self._send(400, "Google n'a pas confirmé cette autorisation pour " + name + ".", "text/html; charset=utf-8")
                    return
                try:
                    tokens = exchange_google_code(
                        os.environ.get("GOOGLE_CLIENT_ID", ""),
                        credential("GOOGLE_CLIENT_SECRET"),
                        code,
                        verifier,
                    )
                    email = email_from_id_token(str(tokens.get("id_token") or ""))
                except Exception:
                    self._send(400, "L'échange avec Google a échoué.", "text/html; charset=utf-8")
                    return
                if not gate.find(email):
                    self._send(403, "Ce compte Google n'est pas autorisé.", "text/html; charset=utf-8")
                    return
                if not scope_granted(str(tokens.get("scope") or ""), GOOGLE_SERVICES[service]["scope"]):
                    self._send(
                        403,
                        "<p>" + name + " n'est pas connecté : l'accès en lecture demandé n'a pas été accordé dans la fenêtre Google. "
                        "Réessaie et coche la case demandée.</p><p><a href=\"/\">Retour</a></p>",
                        "text/html; charset=utf-8",
                    )
                    return
                connectors.save(service, {
                    "email": email,
                    "refresh_token": tokens.get("refresh_token") or "",
                    "access_token": tokens.get("access_token") or "",
                })
                self._send(200, "<p>" + name + " est connecté pour " + html.escape(email) + '.</p><p><a href="/">Retour</a></p>', "text/html; charset=utf-8")
                return
            if path == "/oauth/slack":
                params = parse_qs(query)
                state = (params.get("state") or [""])[0]
                code = (params.get("code") or [""])[0]
                _verifier, service = oauth_pending.pop(state, ("", ""))
                if service != "slack" or not code:
                    self._send(400, "Slack n'a pas confirmé cette autorisation.", "text/html; charset=utf-8")
                    return
                try:
                    data = exchange_slack_code(
                        os.environ.get("SLACK_CLIENT_ID", ""),
                        credential("SLACK_CLIENT_SECRET"),
                        code,
                    )
                except Exception:
                    self._send(400, "L'échange avec Slack a échoué.", "text/html; charset=utf-8")
                    return
                if not data.get("ok") or not data.get("access_token"):
                    self._send(400, "Slack a refusé cette autorisation.", "text/html; charset=utf-8")
                    return
                if not scope_granted(str(data.get("scope") or ""), "channels:read"):
                    self._send(
                        403,
                        "<p>Slack n'est pas connecté : les accès en lecture demandés n'ont pas été accordés.</p><p><a href=\"/\">Retour</a></p>",
                        "text/html; charset=utf-8",
                    )
                    return
                team = str((data.get("team") or {}).get("name") or "")
                connectors.save("slack", {"token": data.get("access_token"), "team": team, "scope": data.get("scope") or SLACK_SCOPES})
                self._send(
                    200,
                    "<p>Slack est connecté" + (" pour " + html.escape(team) if team else "") + '.</p><p><a href="/">Retour</a></p>',
                    "text/html; charset=utf-8",
                )
                return
            if path == "/v1/me":
                email = gate.email_for(self._token())
                headers = None
                invited = None if email else studio.invite_session_member(self._token())
                if invited:
                    # Signed in through a personal invitation link: stay that member,
                    # even on this PC where the owner session would otherwise open by itself.
                    self._send(200, {"email": invited})
                    return
                if not email:
                    candidate, error = identity_email(
                        self.client_address[0],
                        self.headers.get("Tailscale-User-Login") or "",
                        gate.find("annaoptimusgg@gmail.com")["email"] if gate.find("annaoptimusgg@gmail.com") else "",
                    )
                    if not candidate:
                        self._send(401, {"error": error})
                        return
                    token, error = gate.accept(candidate)
                    if not token and studio.invited_email(candidate):
                        # An invitation by email opens the sign-in, even if the email is not on the allow-list.
                        token = gate.open_as(candidate)
                        error = ""
                        try:
                            studio.note_invite_opened(candidate, "email")
                        except Exception:
                            pass
                    if not token:
                        self._send(401, {"error": error})
                        return
                    email = gate.email_for(token)
                    headers = {"Set-Cookie": "alwaysbot=" + token + "; HttpOnly; SameSite=Lax; Path=/"}
                self._send(200, {"email": email}, headers=headers)
                return
            if not self._guard():
                return
            if self._guest_blocked(path, self.GUEST_GET):
                return
            if path == "/v1/routines":
                params = parse_qs(query)
                bot_id = (params.get("bot") or [""])[0]
                routine_id = (params.get("id") or [""])[0]
                try:
                    if routine_id:
                        self._send(200, {"routine": routines.get(routine_id), "history": routines.history(routine_id)})
                    else:
                        self._send(200, {"routines": routines.list(bot_id)})
                except LookupError as exc:
                    self._send(404, {"error": str(exc)})
                return
            if path == "/v1/studio":
                self._send(200, studio.view(self._me()))
                return
            if path == "/v1/journal":
                params = parse_qs(query)
                try:
                    self._send(200, studio.journal_feed(
                        self._me(),
                        (params.get("kind") or [""])[0],
                        (params.get("project") or [""])[0],
                    ))
                except PermissionError as exc:
                    self._send(403, {"error": str(exc)})
                return
            if path == "/v1/erasure":
                params = parse_qs(query)
                try:
                    self._send(200, studio.erasure_view(self._me(), (params.get("person") or [""])[0]))
                except PermissionError as exc:
                    self._send(403, {"error": str(exc)})
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                return
            if path == "/v1/rooms":
                project_id = (parse_qs(query).get("project") or [""])[0]
                try:
                    self._send(200, {"room": studio.room_view(project_id, self._me())})
                except PermissionError as exc:
                    self._send(403, {"error": str(exc)})
                except LookupError as exc:
                    self._send(404, {"error": str(exc)})
                return
            if path == "/v1/search":
                query = (parse_qs(query).get("q") or [""])[0]
                self._send(200, {"query": query, "results": studio.search(query, actor=self._me())})
                return
            if path == "/v1/connectors":
                self._send(200, {"connectors": connectors.catalog()})
                return
            if path == "/v1/records":
                self._send(200, records.view(), headers={"Cache-Control": "no-store"})
                return
            if path == "/v1/records/open":
                item_id = (parse_qs(query).get("id") or [""])[0]
                try:
                    self._send(200, records.open_item(item_id), headers={"Cache-Control": "no-store"})
                except LookupError as exc:
                    self._send(404, {"error": str(exc)}, headers={"Cache-Control": "no-store"})
                return
            if path == "/v1/records/file":
                params = parse_qs(query)
                item_id = (params.get("id") or [""])[0]
                inline = (params.get("inline") or [""])[0] == "1"
                try:
                    payload, info = records.read_file(item_id)
                except LookupError as exc:
                    self._send(404, {"error": str(exc)}, headers={"Cache-Control": "no-store"})
                    return
                mime = str(info.get("type") or "application/octet-stream")
                name = str(info.get("name") or "piece")
                if inline and (mime in {"image/png", "image/jpeg", "image/gif", "image/webp"} or mime == "application/pdf"):
                    disposition = _download_name(name).replace("attachment;", "inline;", 1)
                else:
                    disposition = _download_name(name)
                    mime = "application/octet-stream"
                self._send(200, payload, mime, {
                    "Content-Disposition": disposition,
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "no-store",
                })
                return
            if path == "/v1/vault":
                self._send(200, {"secrets": bot.vault.public_list()})
                return
            if path == "/v1/coffre":
                try:
                    files = bot.coffre.public_list()
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                    return
                self._send(200, {"files": files}, headers={"Cache-Control": "no-store"})
                return
            if path == "/v1/coffre/preview":
                file_id = (parse_qs(query).get("id") or [""])[0]
                try:
                    self._send(200, {"file": bot.coffre.preview(file_id)}, headers={"Cache-Control": "no-store"})
                except LookupError as exc:
                    self._send(404, {"error": str(exc)})
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                return
            if path == "/v1/coffre/file":
                params = parse_qs(query)
                file_id = (params.get("id") or [""])[0]
                inline = (params.get("inline") or [""])[0] == "1"
                try:
                    payload = bot.coffre.read(file_id)
                    info = bot.coffre.get_info(file_id)
                except LookupError as exc:
                    self._send(404, {"error": str(exc)})
                    return
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                    return
                mime = info["type"]
                if inline and mime in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
                    disposition = _download_name(info["name"]).replace("attachment;", "inline;", 1)
                else:
                    disposition = _download_name(info["name"])
                    mime = "application/octet-stream"
                self._send(200, payload, mime, {
                    "Content-Disposition": disposition,
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "no-store",
                })
                return
            if path == "/v1/backups":
                self._send(200, {"backups": list_backups(backup_dest), "every": "une fois par jour"})
                return
            if path == "/v1/hosts":
                self._send(200, pool.view())
                return
            if path == "/v1/bots/linux":
                # Un Linux séparé par agent : where this agent's own Linux stands.
                bot_id = (parse_qs(query).get("id") or [""])[0]
                if not studio.has_bot(bot_id):
                    self._send(404, {"error": "Ce bot n'existe plus."})
                    return
                try:
                    self._send(200, bot.linux.status(bot_id))
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                return
            if path == "/v1/bots/web":
                # Le bot navigue dans son environnement. L'humain voit la page, l'adresse et les étapes.
                bot_id = (parse_qs(query).get("id") or [""])[0]
                if not studio.has_bot(bot_id):
                    self._send(404, {"error": "Ce bot n'existe plus."})
                    return
                try:
                    self._send(200, bot.web.view(bot_id), headers={"Cache-Control": "no-store"})
                except ValueError as exc:
                    self._send(400, {"error": str(exc)}, headers={"Cache-Control": "no-store"})
                return
            if path == "/v1/bots/memory":
                bot_id = (parse_qs(query).get("id") or [""])[0]
                try:
                    self._send(200, studio.memory_view(bot_id))
                except LookupError as exc:
                    self._send(404, {"error": str(exc)})
                return
            if path.startswith("/v1/connectors/") and path.endswith("/start"):
                service = path[len("/v1/connectors/"):-len("/start")]
                if service in GOOGLE_SERVICES:
                    client_id = os.environ.get("GOOGLE_CLIENT_ID", "")
                    if not client_id:
                        self._send(200, "La fenêtre Google n'est pas encore branchée. Il manque GOOGLE_CLIENT_ID dans le fichier .env.", "text/plain; charset=utf-8")
                        return
                    state = secrets.token_urlsafe(24)
                    verifier = secrets.token_urlsafe(48)
                    oauth_pending[state] = (verifier, service)
                    self.send_response(302)
                    self.send_header("Location", google_auth_url(client_id, state, verifier, service))
                    self.end_headers()
                    return
                if service == "slack":
                    client_id = os.environ.get("SLACK_CLIENT_ID", "")
                    client_secret = credential("SLACK_CLIENT_SECRET")
                    missing = [key for key, value in (("SLACK_CLIENT_ID", client_id), ("SLACK_CLIENT_SECRET", client_secret)) if not value]
                    if missing:
                        self._send(200, "La fenêtre Slack n'est pas encore branchée. Il manque " + " et ".join(missing) + " dans le fichier .env.", "text/plain; charset=utf-8")
                        return
                    state = secrets.token_urlsafe(24)
                    oauth_pending[state] = ("", service)
                    self.send_response(302)
                    self.send_header("Location", slack_auth_url(client_id, state))
                    self.end_headers()
                    return
            if path == "/v1/chats":
                chat_id = ""
                for part in query.split("&"):
                    if part.startswith("id="):
                        chat_id = unquote(part[3:])
                if not studio.can_access_chat(chat_id, self._me()):
                    self._send(404, {"error": "Cette discussion n'est pas accessible."})
                    return
                chat = studio.chat_view(chat_id)
                if chat and chat["queue"]["pending"] and not chat["queue"]["state"]:
                    kick(chat_id)
                    chat = studio.chat_view(chat_id)
                self._send(200, {"chat": chat})
                return
            if path == "/v1/inbox":
                self._send(200, {"items": inbox.visible()})
                return
            if path == "/v1/board":
                self._send(200, {"tasks": board.tasks(), "notices": board.notices_for("anna")})
                return
            if path == "/v1/offline":
                self._send(200, offline_view(self._me()))
                return
            if path == "/v1/library/files":
                library = []
                for project in studio.view(self._me())["projects"]:
                    library.append({"id": project["id"], "name": project["name"], "icon": project.get("icon") or "▣", "files": project_files.list(project["id"])})
                self._send(200, {"projects": library})
                return
            if path == "/v1/projects/files":
                params = parse_qs(query)
                project_id = (params.get("project") or [""])[0]
                if not _project_exists(project_id, self._me()):
                    self._send(404, {"error": "Ce projet n'existe plus."})
                    return
                self._send(200, {"files": project_files.list(project_id)})
                return
            if path == "/v1/projects/files/preview":
                params = parse_qs(query)
                project_id = (params.get("project") or [""])[0]
                name = (params.get("name") or [""])[0]
                try:
                    if not _project_exists(project_id, self._me()):
                        raise LookupError("Ce projet n'existe plus.")
                    self._send(200, {"file": project_files.preview(project_id, name)})
                except (LookupError, ValueError) as exc:
                    self._send(404, {"error": str(exc)})
                return
            if path == "/v1/projects/files/download":
                params = parse_qs(query)
                project_id = (params.get("project") or [""])[0]
                name = (params.get("name") or [""])[0]
                inline = (params.get("inline") or [""])[0] == "1"
                try:
                    if not _project_exists(project_id, self._me()):
                        raise LookupError("Ce projet n'existe plus.")
                    target = project_files.path(project_id, name)
                except (LookupError, ValueError) as exc:
                    self._send(404, {"error": str(exc)})
                    return
                mime = project_files._info(target)["type"]
                # Only images and PDFs open in the browser; anything else is downloaded, never run as a page.
                if inline and (mime in {"image/png", "image/jpeg", "image/gif", "image/webp"} or mime == "application/pdf"):
                    disposition = _download_name(target.name).replace("attachment;", "inline;", 1)
                else:
                    disposition = _download_name(target.name)
                    mime = "application/octet-stream"
                self._send(200, target.read_bytes(), mime, {"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"})
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path.startswith("/hooks/routines/"):
                # Déclencheur : the secret is in the URL or a header; no session is needed.
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(min(length, 20000)).decode("utf-8", "replace") if length > 0 else ""
                self._routine_hook(path, self.path.partition("?")[2], raw)
                return
            try:
                body = self._body()
            except json.JSONDecodeError:
                self._send(400, {"error": "invalid JSON"})
                return
            if path == "/v1/invite/accept":
                session = studio.open_invite_session(str(body.get("token") or ""))
                if not session:
                    self._send(403, {"error": "Ce lien d'invitation n'est plus valable."})
                    return
                member = studio.invite_session_member(session) or ""
                self._send(
                    200,
                    {"email": member},
                    headers={"Set-Cookie": "alwaysbot=" + session + "; HttpOnly; SameSite=Lax; Path=/"},
                )
                return
            if path == "/v1/login":
                token, error = gate.login(str(body.get("email") or ""), str(body.get("password") or ""))
                if not token:
                    self._send(401, {"error": error})
                    return
                self._send(200, {"email": gate.email_for(token)}, headers={"Set-Cookie": "alwaysbot=" + token + "; HttpOnly; SameSite=Lax; Path=/"})
                return
            if path == "/v1/logout":
                gate.logout(self._token())
                studio.close_invite_session(self._token())
                self._send(200, {"ok": True}, headers={"Set-Cookie": "alwaysbot=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"})
                return
            if path == "/v1/hosts/declare" and not gate.email_for(self._token()):
                # Another machine declares itself with the session token it got by signing in.
                given = (self.headers.get("Authorization") or "").strip()
                bearer = given[7:].strip() if given.lower().startswith("bearer ") else ""
                if not bearer or not gate.email_for(bearer):
                    self._send(401, {"error": "connexion requise"})
                    return
                if studio.identity(gate.email_for(bearer) or "") != OWNER:
                    self._send(403, {"error": "Une machine n'entre dans le projet que si son owner l'a autorisée."})
                    return
                try:
                    name = str(body.get("name") or "")
                    if not name.strip():
                        raise ValueError("Il manque le nom de la machine.")
                    offers = body.get("offers")
                    if pool.self_name and name.strip() == pool.self_name:
                        raise ValueError("Ce nom est celui de cette machine.")
                    host = pool.declare(name, offers)
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                    return
                self._send(200, {"machine": host, "hosts": pool.view()})
                return
            if not self._guard():
                return
            if self._guest_blocked(path, self.GUEST_POST):
                return
            me = self._me()
            if path == "/v1/erasure":
                try:
                    result = studio.erase_person(me, str(body.get("person") or ""), str(body.get("confirm") or ""))
                except PermissionError as exc:
                    self._send(403, {"error": str(exc)})
                    return
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                    return
                self._send(200, result)
                return
            if path == "/v1/hosts/declare":
                try:
                    name = str(body.get("name") or "").strip()
                    if not name or name == pool.self_name:
                        host = pool.declare_self(pool.self_name or local_name(bot.home))
                    else:
                        host = pool.declare(name, body.get("offers"))
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                    return
                self._send(200, {"machine": host, "hosts": pool.view()})
                return
            try:
                if path == "/v1/bots":
                    self._send(200, {"bot": studio.add_bot(str(body.get("name") or ""), str(body.get("role") or ""), str(body.get("color") or ""), str(body.get("icon") or ""))})
                    return
                if path == "/v1/bots/pin":
                    studio.pin_bot(str(body.get("id") or ""), bool(body.get("pinned")))
                    self._send(200, studio.view(me))
                    return
                if path == "/v1/projects":
                    self._send(200, {"project": studio.add_project(str(body.get("name") or ""), str(body.get("icon") or "▣"), me)})
                    return
                if path == "/v1/projects/invite":
                    try:
                        member = studio.invite(str(body.get("project") or ""), me, str(body.get("who") or ""))
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"member": member, "studio": studio.view(me)})
                    return
                if path == "/v1/projects/members/role":
                    try:
                        member = studio.set_member_role(
                            str(body.get("project") or ""), me, str(body.get("member") or ""), str(body.get("role") or "")
                        )
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"member": member, "studio": studio.view(me)})
                    return
                if path == "/v1/projects/members/remove":
                    try:
                        studio.remove_member(str(body.get("project") or ""), me, str(body.get("member") or ""))
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"studio": studio.view(me)})
                    return
                if path in ("/v1/projects/memory", "/v1/projects/memory/delete"):
                    try:
                        if path.endswith("/delete"):
                            memory = studio.remove_project_memory(str(body.get("project") or ""), me, int(body.get("index")))
                        else:
                            memory = studio.add_project_memory(str(body.get("project") or ""), me, clean(str(body.get("text") or "")))
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except (TypeError, ValueError) as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"memory": memory, "studio": studio.view(me)})
                    return
                if path == "/v1/rooms":
                    try:
                        room, pending = studio.room_post(
                            str(body.get("project") or ""), me, clean(str(body.get("text") or "")), str(body.get("parent") or "")
                        )
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    kick_room(str(body.get("project") or ""), pending)
                    self._send(200, {"room": room})
                    return
                if path == "/v1/items/move":
                    if str(body.get("kind") or "") == "project" and not studio.is_owner(str(body.get("id") or ""), me):
                        self._send(403, {"error": "Réservé au propriétaire du projet."})
                        return
                    studio.move(str(body.get("kind") or ""), str(body.get("id") or ""), int(body.get("direction") or -1))
                    self._send(200, studio.view(me))
                    return
                if path == "/v1/items/rename":
                    kind = str(body.get("kind") or "")
                    item_id = str(body.get("id") or "")
                    if (kind == "chat" and not studio.can_access_chat(item_id, me)) or (
                        kind == "project" and not studio.is_owner(item_id, me)
                    ) or (kind == "bot" and me != OWNER):
                        self._send(403, {"error": "Tu ne peux pas renommer cet élément."})
                        return
                    try:
                        item = studio.rename(str(body.get("kind") or ""), str(body.get("id") or ""), str(body.get("name") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"item": item})
                    return
                if path == "/v1/bots/instructions":
                    try:
                        saved = studio.set_instructions(str(body.get("id") or ""), str(body.get("instructions") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"bot": saved})
                    return
                if path == "/v1/bots/skills":
                    # Skills métier : finance, comptabilité, e-commerce, dropshipping, système type Odoo.
                    try:
                        saved = studio.set_skills(str(body.get("id") or ""), body.get("skills"))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"bot": saved})
                    return
                if path == "/v1/bots/spend-limit":
                    try:
                        saved = studio.set_spend_limit(str(body.get("id") or ""), body.get("limit"))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"bot": saved})
                    return
                if path == "/v1/routines":
                    bot_id = str(body.get("bot_id") or "")
                    if not studio.has_bot(bot_id):
                        self._send(404, {"error": "Ce bot n'existe plus."})
                        return
                    try:
                        routine = routines.create(bot_id, body)
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"routine": routine})
                    return
                if path in ("/v1/routines/update", "/v1/routines/enable", "/v1/routines/secret"):
                    routine_id = str(body.get("id") or "")
                    try:
                        if path.endswith("/enable"):
                            routine = routines.set_enabled(routine_id, bool(body.get("enabled")))
                        elif path.endswith("/secret"):
                            routine = routines.new_secret(routine_id)
                        else:
                            routine = routines.update(routine_id, body)
                    except (LookupError, ValueError) as exc:
                        self._routine_error(exc)
                        return
                    self._send(200, {"routine": routine})
                    return
                if path == "/v1/routines/delete":
                    try:
                        routines.delete(str(body.get("id") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"ok": True})
                    return
                if path == "/v1/routines/run":
                    routine_id = str(body.get("id") or "")
                    try:
                        routines.get(routine_id)
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    run = run_routine(routine_id, "manual")
                    self._send(200, {"run": run, "routine": routines.get(routine_id), "history": routines.history(routine_id)})
                    return
                if path == "/v1/bots/restart":
                    try:
                        restarted = studio.restart(str(body.get("id") or ""), me)
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    if restarted.get("ok"):
                        for waiting_chat in restarted.get("chats") or []:
                            kick(waiting_chat)
                        for project_id, root_id in restarted.get("rooms") or []:
                            kick_room(project_id, [root_id])
                    self._send(200 if restarted.get("ok") else 409, restarted)
                    return
                if path == "/v1/bots/pause":
                    paused = bool(body.get("paused"))
                    try:
                        paused_bot = studio.pause_bot(str(body.get("id") or ""), paused)
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    if not paused:
                        # Resume: the waiting messages and room mentions of this bot are answered as usual.
                        for waiting_chat in studio.waiting_chats(paused_bot["id"]):
                            kick(waiting_chat)
                        for project_id, root_id in studio.room_waiting_for(paused_bot["id"]):
                            kick_room(project_id, [root_id])
                        threading.Thread(target=improve_pending, daemon=True).start()
                    self._send(200, {"bot": paused_bot})
                    return
                if path == "/v1/bots/linux":
                    bot_id = str(body.get("id") or "")
                    if not studio.has_bot(bot_id):
                        self._send(404, {"error": "Ce bot n'existe plus."})
                        return
                    action = str(body.get("action") or "prepare")
                    try:
                        if action == "check":
                            self._send(200, bot.linux.check(bot_id))
                        elif action == "prepare":
                            self._send(200, bot.linux.prepare(bot_id))
                        else:
                            self._send(400, {"error": "Action inconnue."})
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                    return
                if path == "/v1/bots/web":
                    bot_id = str(body.get("id") or "")
                    if not studio.has_bot(bot_id):
                        self._send(404, {"error": "Ce bot n'existe plus."})
                        return
                    action = str(body.get("action") or "status")
                    try:
                        if action == "status":
                            view = bot.web.view(bot_id)
                        else:
                            view = bot.web.act(
                                bot_id,
                                action,
                                "humain",
                                url=str(body.get("url") or ""),
                                query=str(body.get("query") or ""),
                                link=str(body.get("link") or ""),
                                field=str(body.get("field") or ""),
                                value=str(body.get("value") or ""),
                            )
                    except ValueError as exc:
                        try:
                            view = bot.web.view(bot_id)
                        except ValueError:
                            view = {}
                        view["error"] = str(exc)
                        self._send(400, view, headers={"Cache-Control": "no-store"})
                        return
                    self._send(200, view, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/bots/hide":
                    try:
                        hidden_bot = studio.hide_bot(str(body.get("id") or ""), bool(body.get("hidden")))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"bot": hidden_bot})
                    return
                if path == "/v1/bots/template":
                    try:
                        saved = studio.save_template(str(body.get("id") or ""), str(body.get("name") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"template": saved, "studio": studio.view(me)})
                    return
                if path == "/v1/bots/template/delete":
                    try:
                        studio.delete_template(str(body.get("id") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"studio": studio.view(me)})
                    return
                if path == "/v1/bots/from-template":
                    try:
                        created = studio.create_from_template(
                            str(body.get("template") or ""),
                            str(body.get("name") or ""),
                            body.get("private"),
                        )
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {
                        "bot": created["bot"],
                        "private": created["private"],
                        "chats": created["chats"],
                        "files": created["files"],
                        "studio": studio.view(me),
                    })
                    return
                if path == "/v1/projects/files":
                    project_id = str(body.get("project") or "")
                    if not _project_exists(project_id, self._me()):
                        self._send(404, {"error": "Ce projet n'existe plus."})
                        return
                    try:
                        saved = project_files.save_base64(project_id, str(body.get("name") or ""), str(body.get("content") or ""))
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"file": saved})
                    return
                if path == "/v1/projects/files/delete":
                    project_id = str(body.get("project") or "")
                    if not _project_exists(project_id, self._me()):
                        self._send(404, {"error": "Ce projet n'existe plus."})
                        return
                    try:
                        project_files.delete(project_id, str(body.get("name") or ""))
                    except (LookupError, ValueError) as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"ok": True})
                    return
                if path == "/v1/items/pin":
                    kind = str(body.get("kind") or "")
                    item_id = str(body.get("id") or "")
                    if (kind == "chat" and not studio.can_access_chat(item_id, me)) or (
                        kind == "project" and not studio.is_owner(item_id, me)
                    ) or (kind == "bot" and me != OWNER):
                        self._send(403, {"error": "Tu ne peux pas épingler cet élément."})
                        return
                    studio.pin(str(body.get("kind") or ""), str(body.get("id") or ""), bool(body.get("pinned")))
                    self._send(200, studio.view(me))
                    return
                if path == "/v1/items/star":
                    kind = str(body.get("kind") or "")
                    item_id = str(body.get("id") or "")
                    if kind not in ("chat", "project"):
                        self._send(400, {"error": "On met une étoile sur une discussion ou un projet."})
                        return
                    if (kind == "chat" and not studio.can_access_chat(item_id, me)) or (
                        kind == "project" and not studio.is_member(item_id, me)
                    ):
                        self._send(403, {"error": "Tu ne peux pas mettre une étoile sur cet élément."})
                        return
                    studio.star(kind, item_id, bool(body.get("starred")), me)
                    self._send(200, studio.view(me))
                    return
                if path == "/v1/projects/marker":
                    project_id = str(body.get("id") or "")
                    if not studio.is_member(project_id, me):
                        self._send(403, {"error": "Tu ne fais pas partie de ce projet."})
                        return
                    try:
                        studio.set_marker(project_id, str(body.get("marker") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, studio.view(me))
                    return
                if path == "/v1/memory":
                    bot_id = str(body.get("bot_id") or "")
                    try:
                        memory = studio.remember(bot_id, str(body.get("text") or ""), str(body.get("kind") or "fact"))
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    graph = {"nodes": [], "links": []}
                    if studio.has_bot(bot_id):
                        try:
                            graph = studio.memory_view(bot_id)["graph"]
                        except LookupError:
                            graph = {"nodes": [], "links": []}
                    self._send(200, {"memory": memory, "graph": graph})
                    return
                if path in ("/v1/bots/memory/delete", "/v1/bots/memory/link", "/v1/bots/memory/unlink"):
                    bot_id = str(body.get("id") or body.get("bot_id") or "")
                    try:
                        if path.endswith("/delete"):
                            saved = studio.forget_memory_node(bot_id, str(body.get("node") or ""))
                        elif path.endswith("/unlink"):
                            saved = studio.unlink_memory(
                                bot_id, str(body.get("from") or ""), str(body.get("to") or ""), str(body.get("rel") or "")
                            )
                        else:
                            saved = studio.link_memory(
                                bot_id, str(body.get("from") or ""), str(body.get("to") or ""), str(body.get("rel") or "")
                            )
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, saved)
                    return
                if path == "/v1/chats/unread":
                    if not studio.can_access_chat(str(body.get("id") or ""), me):
                        self._send(404, {"error": "Cette discussion n'est pas accessible."})
                        return
                    studio.mark_unread(str(body.get("id") or ""))
                    self._send(200, {"ok": True})
                    return
                if path == "/v1/vault":
                    try:
                        name = check_name(str(body.get("name") or ""))
                        bot.vault.put(name, str(body.get("value") or ""))
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"ok": True, "secrets": bot.vault.public_list()})
                    return
                if path == "/v1/backups":
                    try:
                        made = backup_now(bot.home, backup_dest)
                    except BackupError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    except OSError:
                        self._send(400, {"error": "La sauvegarde n'a pas pu être écrite."})
                        return
                    self._send(200, {"ok": True, "backup": made, "backups": list_backups(backup_dest)})
                    return
                if path == "/v1/backups/restore":
                    try:
                        result = restore(bot.home, backup_dest, str(body.get("id") or ""))
                    except BackupError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    except OSError:
                        self._send(400, {"error": "La restauration n'a pas abouti. Les données n'ont pas été mélangées."})
                        return
                    self._send(200, result)
                    return
                if path == "/v1/vault/delete":
                    name = " ".join(str(body.get("name") or "").split())
                    if not bot.vault.delete(name):
                        self._send(404, {"error": "Ce secret n'existe pas."})
                        return
                    self._send(200, {"ok": True, "secrets": bot.vault.public_list()})
                    return
                if path == "/v1/coffre":
                    try:
                        saved = bot.coffre.put_base64(str(body.get("name") or ""), str(body.get("content") or ""))
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"ok": True, "file": saved}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/coffre/delete":
                    if not bot.coffre.delete(str(body.get("id") or "")):
                        self._send(404, {"error": "Ce fichier n'existe plus."})
                        return
                    try:
                        files = bot.coffre.public_list()
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"ok": True, "files": files}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/records/account":
                    confidential = as_bool(body.get("confidential"))
                    project_id = str(body.get("project") or "")
                    code, message = _piece_choice(me, project_id, confidential)
                    if code:
                        self._send(code, {"error": message})
                        return
                    try:
                        saved = records.connect_account(
                            str(body.get("name") or ""),
                            str(body.get("url") or ""),
                            str(body.get("secret") or ""),
                            str(body.get("username") or ""),
                            str(body.get("auth") or "bearer"),
                            project_id,
                            confidential,
                        )
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {**saved, "records": records.view()}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/records/account/remove":
                    try:
                        saved = records.disconnect_account(str(body.get("id") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {**saved, "records": records.view()}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/records/gmail":
                    confidential = as_bool(body.get("confidential"))
                    project_id = str(body.get("project") or "")
                    code, message = _piece_choice(me, project_id, confidential)
                    if code:
                        self._send(code, {"error": message})
                        return
                    try:
                        saved = records.pull_gmail(project_id, confidential)
                    except (ValueError, RecordsError) as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {**saved, "records": records.view()}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/records/pull":
                    account_id = str(body.get("id") or "")
                    found = next((item for item in records.view()["accounts"] if item["id"] == account_id), None)
                    if found is None:
                        self._send(404, {"error": "Ce compte n'existe plus."})
                        return
                    if not found["confidential"]:
                        code, message = _piece_choice(me, str(found.get("project_id") or ""), False)
                        if code:
                            self._send(code, {"error": message})
                            return
                    try:
                        saved = records.pull_account(account_id)
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    except (ValueError, RecordsError) as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {**saved, "records": records.view()}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/records/import":
                    confidential = as_bool(body.get("confidential"))
                    project_id = str(body.get("project") or "")
                    code, message = _piece_choice(me, project_id, confidential)
                    if code:
                        self._send(code, {"error": message})
                        return
                    try:
                        saved = records.import_file(
                            str(body.get("kind") or ""),
                            str(body.get("name") or ""),
                            str(body.get("content") or ""),
                            project_id,
                            confidential,
                            str(body.get("title") or ""),
                            str(body.get("ref") or ""),
                            str(body.get("date") or ""),
                            str(body.get("amount") or ""),
                            str(body.get("currency") or ""),
                            str(body.get("party") or ""),
                        )
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {**saved, "records": records.view()}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/records/remove":
                    try:
                        saved = records.remove_item(str(body.get("id") or ""))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {**saved, "records": records.view()}, headers={"Cache-Control": "no-store"})
                    return
                if path == "/v1/connectors/disconnect":
                    connectors.disconnect(str(body.get("id") or ""))
                    self._send(200, {"connectors": connectors.catalog()})
                    return
                if path == "/v1/connectors/connect":
                    service = str(body.get("id") or "")
                    try:
                        if service in GOOGLE_SERVICES:
                            name = GOOGLE_SERVICES[service]["name"]
                            self._send(400, {"error": name + " s'ouvre dans la fenêtre Google, pas avec un mot de passe."})
                            return
                        if service == "slack":
                            self._send(400, {"error": "Slack s'ouvre dans la fenêtre Slack, pas avec un mot de passe."})
                            return
                        if service == "github":
                            login = github_login(str(body.get("secret") or ""))
                            connectors.save(service, {"token": body.get("secret") or ""})
                            self._send(200, {"ok": True, "detail": [login], "connectors": connectors.catalog()})
                            return
                    except Exception as exc:
                        self._send(400, {"error": "Connexion refusée. " + type(exc).__name__})
                        return
                    self._send(400, {"error": "Ce connecteur n'est pas encore disponible."})
                    return
                if path == "/v1/chats":
                    try:
                        chat = studio.open_chat(str(body.get("bot_id") or ""), str(body.get("project_id") or ""), me)
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                        return
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"chat": chat})
                    return
                if path == "/v1/rooms/read":
                    try:
                        studio.mark_room_read(str(body.get("project") or ""), me)
                    except Exception:  # a room that is gone needs no read mark
                        pass
                    self._send(200, {"ok": True})
                    return
                if path == "/v1/chats/read":
                    if not studio.can_access_chat(str(body.get("id") or ""), me):
                        self._send(404, {"error": "Cette discussion n'est pas accessible."})
                        return
                    studio.mark_read(str(body.get("id") or ""))
                    self._send(200, {"ok": True})
                    return
                if path == "/v1/send-mode":
                    # Brouillon avant envoi, ou envoi direct : this person's choice, kept on the server.
                    try:
                        mode = studio.set_send_mode(me, str(body.get("mode") or ""))
                    except ValueError as exc:
                        self._send(400, {"error": str(exc)})
                        return
                    self._send(200, {"send_mode": mode})
                    return
                if path in ("/v1/chats/draft", "/v1/chats/draft/delete"):
                    chat_id = str(body.get("id") or "")
                    if not studio.can_access_chat(chat_id, me):
                        self._send(403, {"error": "Cette discussion n'est pas accessible."})
                        return
                    try:
                        if path.endswith("/delete"):
                            studio.take_draft(chat_id)
                            chat = studio.chat_view(chat_id)
                        else:
                            chat = studio.set_draft(chat_id, clean(str(body.get("text") or "")))
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    self._send(200, {"chat": chat})
                    return
                if path == "/v1/chats/draft/send":
                    # Envoyer a draft: it becomes a real message of this discussion, answered like any other.
                    chat_id = str(body.get("id") or "")
                    if not studio.can_access_chat(chat_id, me):
                        self._send(403, {"error": "Cette discussion n'est pas accessible."})
                        return
                    try:
                        text = studio.take_draft(chat_id).strip()
                    except LookupError as exc:
                        self._send(404, {"error": str(exc)})
                        return
                    if not text:
                        self._send(400, {"error": "Il n'y a pas de brouillon dans cette discussion."})
                        return
                    if not offline_now(body):
                        studio.enqueue(chat_id, clean(text))
                        note_send(me, chat_id, "draft", len(text))
                        kick(chat_id)
                        self._send(200, {"status": "queued", "chat": studio.chat_view(chat_id), "offline": offline.state()})
                        return
                    # No network: the draft gets the same offline handling as a normal message,
                    # and the draft stays if that handling fails.
                    try:
                        status, payload = offline_message(text, chat_id, chat_id, me)
                    except Exception:
                        studio.restore_draft(chat_id, text)
                        raise
                    if payload.get("status") != "waiting":
                        note_send(me, chat_id, "draft", len(text))
                    payload["chat"] = studio.chat_view(chat_id)
                    self._send(status, payload)
                    return
                if path == "/v1/chat":
                    text = clean(str(body.get("message") or "").strip())
                    if not text:
                        self._send(400, {"error": "message is required"})
                        return
                    chat_check = str(body.get("chat_id") or "")
                    if (chat_check or me != OWNER) and not studio.can_access_chat(chat_check, me):
                        self._send(403, {"error": "Cette discussion n'est pas accessible."})
                        return
                    thread = str(body.get("thread") or "principal")
                    forced = str(body.get("force_mode") or "")
                    if forced in ("ask", "local", "improve"):
                        offline.set_mode(forced, me)
                    treat_offline = bool(body.get("offline")) or not offline.state()["online"]
                    if treat_offline:
                        chat_id = str(body.get("chat_id") or "")
                        status, payload = offline_message(text, chat_id, thread, me)
                        if payload.get("status") != "waiting":
                            note_send(me, chat_id, "direct", len(text))
                        self._send(status, payload)
                        return
                    chat_id = str(body.get("chat_id") or "")
                    if chat_id and studio.chat(chat_id) is not None:
                        # Kept at once, then answered together with the other messages
                        # of this discussion that are still waiting for a reply.
                        chat = studio.enqueue(chat_id, clean(text))
                        note_send(me, chat_id, "direct", len(text))
                        kick(chat_id)
                        self._send(200, {"status": "queued", "chat": studio.chat_view(chat_id) or chat, "offline": offline.state()})
                        return
                    reply = bot.chat(text, studio.bot_brief(chat_id), studio.history(chat_id), agent_id=studio.bot_of_chat(chat_id))
                    if chat_id:
                        note_spend(studio.bot_of_chat(chat_id), reply, me)
                    inbox.touch(thread, text[:80], int(time.time()))
                    improve_pending()
                    if chat_id:
                        studio.add_message(chat_id, "user", clean(text))
                        studio.add_message(chat_id, "assistant", clean(str(reply)), getattr(reply, "model", ""), steps=getattr(reply, "steps", None))
                    note_send(me, chat_id, "direct", len(text))
                    self._send(200, {"reply": reply, "model": getattr(reply, "model", ""), "offline": offline.state()})
                    return
                if path == "/v1/offline/mode":
                    try:
                        offline.set_mode(str(body.get("mode") or ""), me)
                    except ValueError:
                        self._send(400, {"error": "Choisis un des trois modes hors ligne."})
                        return
                    self._send(200, offline_view(me))
                    return
                if path == "/v1/offline/online":
                    if me != OWNER:
                        self._send(403, {"error": "Réservé au propriétaire."})
                        return
                    state = offline.set_online(bool(body.get("online")))
                    if state["online"]:
                        improve_pending()
                    self._send(200, offline_view(me))
                    return
                if path == "/v1/offline/back":
                    # The page saw the network come back: improve what was answered on the device.
                    kick_improve()
                    self._send(200, offline_view(me))
                    return
                if path in ("/v1/offline/send", "/v1/offline/drop"):
                    chat_filter = str(body.get("chat_id") or "")
                    ids = body.get("ids")
                    ids = {str(i) for i in ids} if isinstance(ids, list) else None
                    visible = offline_visible(me)

                    def allowed(item: dict, chat_filter=chat_filter, ids=ids) -> bool:
                        if not visible(item):
                            return False
                        if chat_filter and str(item.get("thread") or "") != chat_filter:
                            return False
                        if ids is not None and item["id"] not in ids:
                            return False
                        return True

                    if path == "/v1/offline/drop":
                        dropped = offline.drop_waiting(allowed)
                        by_chat: dict[str, list[str]] = {}
                        for item in dropped:
                            by_chat.setdefault(str(item.get("thread") or ""), []).append(item["id"])
                        for chat_id, item_ids in by_chat.items():
                            if studio.chat(chat_id) is not None:
                                studio.drop_held(chat_id, item_ids)
                        state = offline_view(me)
                        state["dropped"] = len(dropped)
                        self._send(200, state)
                        return
                    taken = offline.claim_waiting(allowed)
                    by_chat = {}
                    loose = []
                    for item in taken:
                        chat_id = str(item.get("thread") or "")
                        if studio.chat(chat_id) is not None:
                            by_chat.setdefault(chat_id, []).append(item)
                        else:
                            loose.append(item)
                    chats = []
                    for chat_id, items in by_chat.items():
                        studio.release_held(chat_id, [item["id"] for item in items])
                        # Kept before this version: the message was not written in its discussion yet.
                        known = {m.get("offline_id") for m in (studio.chat(chat_id) or {}).get("messages", [])}
                        for item in items:
                            if item["id"] not in known:
                                studio.enqueue(chat_id, clean(item["text"]))
                        offline.mark_sent([item["id"] for item in items])
                        for item in items:
                            note_send(me, chat_id, "direct", len(str(item.get("text") or "")))
                        kick(chat_id)
                        chats.append(chat_id)
                    reply = ""
                    if loose:
                        # Messages kept without a discussion (older versions): answered together, as before.
                        text = "\n".join(item["text"] for item in loose)
                        try:
                            reply = bot.chat(text)
                        except Exception:
                            reply = ""
                        offline.mark_sent([item["id"] for item in loose])
                        for item in loose:
                            note_send(me, "", "direct", len(str(item.get("text") or "")))
                    state = offline_view(me)
                    state.update({"reply": reply, "sent": len(taken), "chats": chats})
                    self._send(200, state)
                    return
                if path == "/v1/offline/dismiss":
                    offline.dismiss(str(body.get("id") or ""), offline_visible(me))
                    self._send(200, offline_view(me))
                    return
                if path == "/v1/inbox":
                    inbox.set_flag(str(body["id"]), str(body["flag"]), body.get("value"))
                    self._send(200, {"items": inbox.visible()})
                    return
                if path == "/v1/board":
                    task = board.add(str(body.get("title") or "").strip(), str(body.get("assignee") or ""))
                    self._send(200, {"task": task})
                    return
                if path == "/v1/board/move":
                    result = board.move(
                        str(body["id"]),
                        str(body["column"]),
                        str(body.get("actor") or "anna"),
                        bool(body.get("confirm")),
                    )
                    self._send(200, result)
                    return
            except (ProviderError, ValueError, KeyError) as exc:
                code = 502 if isinstance(exc, ProviderError) else 400
                self._send(code, {"error": str(exc)})
                return
            self._send(404, {"error": "not found"})

        def _routine_hook(self, path: str, query: str, raw: str = "") -> None:
            parts = path[len("/hooks/routines/"):].split("/")
            routine_id = unquote(parts[0]) if parts else ""
            given = unquote(parts[1]) if len(parts) > 1 else ""
            if not given:
                given = (parse_qs(query).get("token") or [""])[0]
            if not given:
                given = (self.headers.get("X-AlwaysBot-Secret") or "").strip()
            if not given:
                auth = (self.headers.get("Authorization") or "").strip()
                given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            routine = routines.check_secret(routine_id, given)
            if routine is None:
                self._send(404, {"error": "Déclencheur inconnu ou secret incorrect."})
                return
            payload = raw.strip()
            if not payload and "data" in parse_qs(query):
                payload = (parse_qs(query).get("data") or [""])[0]
            payload = payload[:4000]
            run = run_routine(routine_id, "trigger", None, payload)
            self._send(200, {"ok": run.get("status") in ("ok", "draft"), "routine": routine.get("name"), "run": {
                key: run.get(key) for key in ("id", "status", "reason", "started_at", "duration_ms", "error")
            }})

        def _routine_error(self, exc: Exception) -> None:
            self._send(404 if isinstance(exc, LookupError) else 400, {"error": str(exc)})

        def log_message(self, fmt: str, *args) -> None:
            # Access lines are not written. If one is formatted, the secret is already masked.
            bot.vault.redact_log(fmt, args)
            return

    server = ThreadingHTTPServer((host, port), Handler)
    print("listening on http://" + host + ":" + str(port), flush=True)
    server.serve_forever()


def main() -> None:
    env_paths = []
    seen = set()
    for candidate in (Path.cwd() / ".env", Path(".env")):
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        load_env_file(candidate)
        env_paths.append(candidate)
    parser = argparse.ArgumentParser(prog="alwaysbot")
    parser.add_argument("--config", default=os.environ.get("ALWAYSBOT_CONFIG", "configs/bot.example.json"))
    parser.add_argument("--home", default=os.environ.get("ALWAYSBOT_HOME", "data"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("health")
    remember = sub.add_parser("remember")
    remember.add_argument("text")
    chat = sub.add_parser("chat")
    chat.add_argument("text")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    bot = _bot(args)
    for candidate in env_paths:
        try:
            absorb_env(candidate, bot.vault)
        except OSError:
            pass
    if args.command == "health":
        print(json.dumps({"ok": True, "bot": bot.name, "memory": str(bot.memory.root)}))
    elif args.command == "remember":
        print(bot.vault.redact(bot.remember(args.text)))
    elif args.command == "chat":
        print(bot.vault.redact(str(bot.chat(args.text))))
    elif args.command == "serve":
        _serve(bot, args.host, args.port)


if __name__ == "__main__":
    main()

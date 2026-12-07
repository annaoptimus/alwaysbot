"""CLI: health, remember, chat once, or a tiny HTTP server."""

from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.config import load_env_file
from alwaysbot.inbox import Inbox
from alwaysbot.offline import Offline
from alwaysbot.projects import Board
from alwaysbot.provider import ProviderError

PAGE = """<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AlwaysBot</title>
<style>
  body { margin: 0; font-family: Georgia, serif; background: #f4f1ea; color: #1c1915; }
  main { max-width: 920px; margin: 0 auto; padding: 28px 20px 48px; }
  h1 { font-weight: 500; font-size: 28px; margin: 0 0 6px; }
  p.note { color: #5c564c; margin: 0 0 14px; }
  #choices { display: grid; gap: 8px; margin: 8px 0 16px; }
  #choices button { text-align: left; background: #fff; border: 1px solid #ddd6c8; }
  #choices button.on { border-color: #1c1915; background: #1c1915; color: #f4f1ea; }
  #banner { display: none; background: #fff; padding: 12px; margin-bottom: 16px; }
  #banner.show { display: block; }
  #log { min-height: 220px; white-space: pre-wrap; }
  form { display: flex; gap: 8px; margin-top: 16px; }
  input, button, select { font: inherit; padding: 8px 10px; }
  input { flex: 1; }
  section { margin-top: 28px; }
  .row { display: flex; justify-content: space-between; gap: 12px; padding: 8px 0; border-bottom: 1px solid #ddd6c8; }
  .cols { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
  .col { background: #fff; padding: 10px; min-height: 80px; }
  button.small { margin-left: 6px; }
</style>
</head>
<body>
<main>
  <h1>AlwaysBot</h1>
  <p class="note" id="status">En ligne</p>
  <div id="banner"></div>
  <div id="choices"></div>
  <div id="log"></div>
  <form id="chat">
    <input id="message" placeholder="Écris ici" autocomplete="off">
    <button>Envoyer</button>
  </form>
  <section>
    <h2>Liste</h2>
    <div id="inbox"></div>
  </section>
  <section>
    <h2>Kanban</h2>
    <form id="task">
      <input id="title" placeholder="Nouvelle tâche">
      <button>Ajouter</button>
    </form>
    <div class="cols" id="board"></div>
  </section>
</main>
<script>
const log = document.getElementById("log");
async function send(url, body) {
  const res = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  return res.json();
}
const labels = {
  ask: ["Demander avant d'envoyer", "Le message reste ici. Au retour du réseau, on te demande si on l'envoie."],
  local: ["Répondre sur cet appareil", "Réponse tout de suite, avec ce qui est déjà sur l'appareil. Rien n'est renvoyé plus tard."],
  improve: ["Répondre ici, améliorer au retour", "Réponse tout de suite. Au retour du réseau, on la refait avec le modèle en ligne et on te dit ce qui a changé."]
};
let mode = "improve";
function paintChoices() {
  document.getElementById("choices").innerHTML = Object.keys(labels).map((key) =>
    '<button type="button" data-mode="' + key + '" class="' + (key === mode ? "on" : "") + '"><strong>' + labels[key][0] + '</strong><br>' + labels[key][1] + '</button>'
  ).join("");
  document.querySelectorAll("#choices button").forEach((button) => {
    button.onclick = async () => {
      mode = button.dataset.mode;
      localStorage.setItem("ab-mode", mode);
      await send("/v1/offline/mode", {mode});
      paint();
    };
  });
}
function paint() {
  const offline = !navigator.onLine;
  document.getElementById("status").textContent = offline ? "Hors ligne · " + labels[mode][0] : "En ligne · " + labels[mode][0];
  paintChoices();
}
function showBanner(html) {
  const banner = document.getElementById("banner");
  banner.innerHTML = html;
  banner.className = html ? "show" : "";
}
const queueKey = "ab-queue";
function queued() { return JSON.parse(localStorage.getItem(queueKey) || "[]"); }
function saveQueue(items) { localStorage.setItem(queueKey, JSON.stringify(items)); }
async function replay() {
  const items = queued();
  if (!items.length || !navigator.onLine) return;
  if (mode === "ask") {
    showBanner(items.length + ' message' + (items.length > 1 ? 's' : '') + ' en attente. <button id="send-now" type="button">Envoyer</button> <button id="keep" type="button">Garder</button>');
    document.getElementById("send-now").onclick = async () => {
      const text = items.map((item) => item.text).join("\\n");
      saveQueue([]);
      showBanner("");
      const data = await send("/v1/chat", {message: text, thread: "principal", offline: false});
      log.textContent += "\\n" + (data.reply || data.error || "") + "\\n";
    };
    document.getElementById("keep").onclick = () => { saveQueue([]); showBanner(""); };
    return;
  }
  for (const item of items) {
    const local = await send("/v1/chat", {message: item.text, thread: "principal", offline: true, force_mode: mode});
    log.textContent += "\\n" + (local.reply || "") + "\\n";
  }
  saveQueue([]);
  if (mode === "improve") await send("/v1/offline/online", {online: true});
  const state = await fetch("/v1/offline").then((res) => res.json());
  if (state.notices && state.notices.length) {
    const notice = state.notices[state.notices.length - 1];
    showBanner('<strong>' + notice.title + '</strong><p>Avant : ' + notice.before + '</p><p>Maintenant : ' + notice.after + '</p><button id="hide-notice" type="button">Vu</button>');
    document.getElementById("hide-notice").onclick = async () => {
      await send("/v1/offline/dismiss", {id: notice.id});
      showBanner("");
    };
  }
}
document.getElementById("chat").onsubmit = async (event) => {
  event.preventDefault();
  const input = document.getElementById("message");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  log.textContent += "\\nToi: " + text + "\\n";
  if (!navigator.onLine) {
    saveQueue(queued().concat([{text}]));
    log.textContent += (mode === "ask" ? "Message gardé. On te demandera de l'envoyer au retour du réseau." : "Message gardé sur cet appareil.") + "\\n";
    paint();
    return;
  }
  const data = await send("/v1/chat", {message: text, thread: "principal", offline: false});
  log.textContent += (data.reply || data.error || "") + "\\n";
  refresh();
};
window.addEventListener("online", async () => { paint(); await replay(); });
window.addEventListener("offline", paint);
mode = localStorage.getItem("ab-mode") || "improve";
send("/v1/offline/mode", {mode}).catch(() => {});
paint();
replay();
async function refresh() {
  const inbox = await fetch("/v1/inbox").then((res) => res.json());
  document.getElementById("inbox").innerHTML = inbox.items.map((item) =>
    '<div class="row"><span>' + (item.pinned ? "Épinglé · " : "") + (item.unread ? "Non lu · " : "") + item.preview + '</span></div>'
  ).join("") || "<p>Rien pour l'instant.</p>";
  const board = await fetch("/v1/board").then((res) => res.json());
  const labels = {todo: "À faire", doing: "En cours", done: "Terminé"};
  document.getElementById("board").innerHTML = ["todo", "doing", "done"].map((column) => {
    const cards = board.tasks.filter((task) => task.column === column).map((task) =>
      '<div>' + task.title +
      '<button class="small" data-id="' + task.id + '" data-column="doing">En cours</button>' +
      '<button class="small" data-id="' + task.id + '" data-column="done">Terminé</button></div>'
    ).join("");
    return '<div class="col"><strong>' + labels[column] + '</strong>' + cards + '</div>';
  }).join("");
  document.querySelectorAll("#board button").forEach((button) => {
    button.onclick = async () => {
      let data = await send("/v1/board/move", {id: button.dataset.id, column: button.dataset.column, actor: "anna"});
      if (data.need_confirm && confirm("Déjà déplacée par " + data.moved_by + " vers " + data.current_column + ". Valider ?")) {
        data = await send("/v1/board/move", {id: button.dataset.id, column: button.dataset.column, actor: "anna", confirm: true});
      }
      refresh();
    };
  });
}
document.getElementById("task").onsubmit = async (event) => {
  event.preventDefault();
  const input = document.getElementById("title");
  if (!input.value.trim()) return;
  await send("/v1/board", {title: input.value.trim()});
  input.value = "";
  refresh();
};
refresh();
</script>
</body>
</html>
"""


def _bot(args) -> Bot:
    return Bot(Path(args.config), Path(args.home))


def _serve(bot: Bot, host: str, port: int) -> None:
    inbox = Inbox(bot.home / "inbox.json")
    board = Board(bot.home / "board.json")
    offline = Offline(bot.home / "offline.json")

    def improve_pending() -> None:
        for item in offline.take_to_improve():
            try:
                cloud = bot.chat(item["text"])
            except ProviderError:
                offline.release(item["id"])
                continue
            offline.finish_improvement(item["id"], cloud)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: dict, content_type: str = "application/json; charset=utf-8") -> None:
            if content_type.startswith("application/json"):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            else:
                raw = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or "0")
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/":
                self._send(200, PAGE, "text/html; charset=utf-8")
                return
            if path == "/health":
                self._send(200, {"ok": True, "bot": bot.name})
                return
            if path == "/v1/inbox":
                self._send(200, {"items": inbox.visible()})
                return
            if path == "/v1/board":
                self._send(200, {"tasks": board.tasks(), "notices": board.notices_for("anna")})
                return
            if path == "/v1/offline":
                self._send(200, offline.state())
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                body = self._body()
            except json.JSONDecodeError:
                self._send(400, {"error": "invalid JSON"})
                return
            try:
                if path == "/v1/chat":
                    text = str(body.get("message") or "").strip()
                    if not text:
                        self._send(400, {"error": "message is required"})
                        return
                    thread = str(body.get("thread") or "principal")
                    forced = str(body.get("force_mode") or "")
                    if forced:
                        offline.set_mode(forced)
                    treat_offline = bool(body.get("offline")) or not offline.state()["online"]
                    if treat_offline:
                        mode = offline.state()["mode"]
                        if mode == "ask":
                            offline.enqueue(text, thread)
                            self._send(200, {"status": "waiting", "reply": "Message gardé. On te demandera de l'envoyer au retour du réseau."})
                            return
                        local_reply = bot.reply_local(text)
                        offline.enqueue(text, thread, local_reply)
                        self._send(200, {"status": mode, "reply": local_reply})
                        return
                    reply = bot.chat(text)
                    inbox.touch(thread, text[:80], int(time.time()))
                    improve_pending()
                    self._send(200, {"reply": reply, "offline": offline.state()})
                    return
                if path == "/v1/offline/mode":
                    self._send(200, offline.set_mode(str(body.get("mode") or "")))
                    return
                if path == "/v1/offline/online":
                    state = offline.set_online(bool(body.get("online")))
                    if state["online"]:
                        improve_pending()
                        state = offline.state()
                    self._send(200, state)
                    return
                if path == "/v1/offline/send":
                    waiting = offline.take_waiting()
                    if not waiting:
                        self._send(200, {"reply": "", "sent": 0})
                        return
                    text = "\n".join(item["text"] for item in waiting)
                    reply = bot.chat(text)
                    self._send(200, {"reply": reply, "sent": len(waiting)})
                    return
                if path == "/v1/offline/dismiss":
                    offline.dismiss(str(body.get("id") or ""))
                    self._send(200, offline.state())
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

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    print("listening on http://" + host + ":" + str(port), flush=True)
    server.serve_forever()


def main() -> None:
    for candidate in (Path.cwd() / ".env", Path(".env")):
        load_env_file(candidate)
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
    if args.command == "health":
        print(json.dumps({"ok": True, "bot": bot.name, "memory": str(bot.memory.root)}))
    elif args.command == "remember":
        print(bot.remember(args.text))
    elif args.command == "chat":
        print(bot.chat(args.text))
    elif args.command == "serve":
        _serve(bot, args.host, args.port)


if __name__ == "__main__":
    main()

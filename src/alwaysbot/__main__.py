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
  p.note { color: #5c564c; margin-top: 0; }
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
  <p class="note">Un bot, sa mémoire, ses fichiers. MiniMax d'abord, DeepSeek s'il tombe.</p>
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
document.getElementById("chat").onsubmit = async (event) => {
  event.preventDefault();
  const input = document.getElementById("message");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  log.textContent += "\\nToi: " + text + "\\n";
  const data = await send("/v1/chat", {message: text, thread: "principal"});
  log.textContent += (data.reply || data.error || "") + "\\n";
  refresh();
};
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
                    reply = bot.chat(text)
                    inbox.touch(str(body.get("thread") or "principal"), text[:80], int(time.time()))
                    self._send(200, {"reply": reply})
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

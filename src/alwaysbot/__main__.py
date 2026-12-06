"""CLI: health, remember, chat once, or a tiny HTTP server."""

from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.provider import ProviderError


def _bot(args) -> Bot:
    return Bot(Path(args.config), Path(args.home))


def _serve(bot: Bot, host: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            if self.path != "/health":
                self._send(404, {"error": "not found"})
                return
            self._send(200, {"ok": True, "bot": bot.name})

        def do_POST(self):  # noqa: N802
            if self.path != "/v1/chat":
                self._send(404, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length") or "0")
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                text = str(body.get("message") or "").strip()
                if not text:
                    self._send(400, {"error": "message is required"})
                    return
                self._send(200, {"reply": bot.chat(text)})
            except ProviderError as exc:
                self._send(502, {"error": str(exc)})
            except (json.JSONDecodeError, ValueError):
                self._send(400, {"error": "invalid JSON"})

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    print("listening on http://" + host + ":" + str(port), flush=True)
    server.serve_forever()


def main() -> None:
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

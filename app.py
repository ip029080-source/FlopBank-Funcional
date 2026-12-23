from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import os
import banco
import chat

ROOT = Path(__file__).resolve().parent


class Handler(BaseHTTPRequestHandler):
    reply = banco.Handler.reply

    def dispatch(self, method):
        path = urlsplit(self.path).path
        if path in ("/chat", "/chat/"):
            if method == "GET":
                return self.reply(200, (ROOT / "chat.html").read_bytes(), "text/html; charset=utf-8")
            return self.reply(404, {"erro": "Página não encontrada."})
        if path.startswith("/chat/api/"):
            original = self.path
            self.path = self.path[len("/chat"):]
            try:
                return getattr(chat.Handler, "do_" + method)(self)
            finally:
                self.path = original
        return getattr(banco.Handler, "do_" + method)(self)

    def do_GET(self):
        return self.dispatch("GET")

    def do_POST(self):
        return self.dispatch("POST")


if __name__ == "__main__":
    if "PORT" in os.environ and not os.environ.get("DATABASE_URL"):
        raise SystemExit("Configure DATABASE_URL para manter os dados na hospedagem.")
    banco.initialize()
    chat.initialize()
    port = int(os.environ.get("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port), Handler).serve_forever()

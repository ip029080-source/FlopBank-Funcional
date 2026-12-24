import json
import sys
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
DATABASE = os.environ.get("DATABASE_URL")
LOCK = threading.Lock()


@contextmanager
def database():
    if DATABASE:
        import psycopg
        db = psycopg.connect(DATABASE)
    else:
        db = sqlite3.connect(ROOT / "flopbank.db")
    try:
        with db:
            yield db
    finally:
        db.close()


def query(db, sql, args=()):
    return db.execute(sql.replace("?", "%s") if DATABASE else sql, args)


def initialize():
    with database() as db:
        query(db, """CREATE TABLE IF NOT EXISTS contas (
            cdp TEXT PRIMARY KEY, nome TEXT NOT NULL, email TEXT NOT NULL,
            saldo BIGINT NOT NULL, cartao INTEGER NOT NULL DEFAULT 0)""")
        query(db, """CREATE TABLE IF NOT EXISTS pox (
            id TEXT PRIMARY KEY, origem TEXT NOT NULL, destino TEXT NOT NULL,
            valor BIGINT NOT NULL, data TEXT NOT NULL)""")


def normalize(value):
    value = str(value).strip()
    if not re.fullmatch(r"(?:[0-9]{11}|[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2})", value):
        raise ValueError("O CDP deve ter 11 dígitos, como 123.456.789-00.")
    digits = re.sub(r"\D", "", value)
    return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"


def create(data):
    cdp = normalize(data.get("cdp", ""))
    nome = str(data.get("nome", "")).strip()
    email = str(data.get("email", "")).strip()
    if not nome or len(nome) > 40 or len(email) > 120:
        raise ValueError("Informe um nome fictício de até 40 caracteres.")
    with LOCK, database() as db:
        if query(db, "SELECT cdp FROM contas WHERE cdp=?", (cdp,)).fetchone():
            raise ValueError("Esse CDP já está cadastrado na demonstração.")
        query(db, "INSERT INTO contas (cdp,nome,email,saldo,cartao) VALUES (?,?,?,?,0)",
              (cdp, nome, email, 100000))
    return {"cdp": cdp}


def transfer(data):
    origin = normalize(data.get("origem", ""))
    target = normalize(data.get("destino", ""))
    amount = data.get("valor")
    if type(amount) is not int or not 0 < amount <= 100000000 or origin == target:
        raise ValueError("Confira o CDP e o valor do Pox.")
    with LOCK, database() as db:
        if not query(db, "SELECT cdp FROM contas WHERE cdp=?", (target,)).fetchone():
            raise ValueError("CDP do destinatário não encontrado.")
        updated = query(db, "UPDATE contas SET saldo=saldo-? WHERE cdp=? AND saldo>=?",
                        (amount, origin, amount))
        if updated.rowcount != 1:
            raise ValueError("Conta de origem inexistente ou saldo insuficiente.")
        query(db, "UPDATE contas SET saldo=saldo+? WHERE cdp=?", (amount, target))
        query(db, "INSERT INTO pox (id,origem,destino,valor,data) VALUES (?,?,?,?,?)",
              (str(uuid.uuid4()), origin, target, amount, datetime.now(timezone.utc).isoformat()))
    return {"ok": True}


def account(cdp):
    cdp = normalize(cdp)
    with LOCK, database() as db:
        row = query(db, "SELECT cdp,nome,email,saldo,cartao FROM contas WHERE cdp=?", (cdp,)).fetchone()
        if not row:
            raise ValueError("CDP não encontrado nesta demonstração.")
        movements = query(db, """SELECT origem,destino,valor,data FROM pox
            WHERE origem=? OR destino=? ORDER BY data DESC LIMIT 100""", (cdp, cdp)).fetchall()
    return {"cdp": row[0], "nome": row[1], "email": row[2], "saldo": row[3],
            "cartao": bool(row[4]), "movimentos": [
                dict(zip(("origem", "destino", "valor", "data"), m)) for m in movements]}


def request_card(data):
    cdp = normalize(data.get("cdp", ""))
    with LOCK, database() as db:
        if query(db, "UPDATE contas SET cartao=1 WHERE cdp=?", (cdp,)).rowcount != 1:
            raise ValueError("CDP não encontrado.")
    return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, value, content_type="application/json; charset=utf-8"):
        body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        try:
            if url.path == "/":
                return self.reply(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/conta":
                return self.reply(200, account(parse_qs(url.query).get("cdp", [""])[0]))
            return self.reply(404, {"erro": "Página não encontrada."})
        except ValueError as exc:
            return self.reply(400, {"erro": str(exc)})
        except Exception:
            return self.reply(500, {"erro": "Não foi possível consultar a conta."})

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError("Pedido inválido.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Pedido inválido.")
            actions = {"/api/criar": create, "/api/pox": transfer, "/api/cartao": request_card}
            if self.path not in actions:
                return self.reply(404, {"erro": "Página não encontrada."})
            return self.reply(200, actions[self.path](data))
        except (ValueError, TypeError) as exc:
            return self.reply(400, {"erro": str(exc)})
        except Exception:
            return self.reply(500, {"erro": "Não foi possível concluir a operação."})



import music
from html import escape

def page(title, content):
    return ('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>' + escape(title) + '</title><style>body{font:17px system-ui;background:#20152e;color:#f5eaff;max-width:680px;margin:8vh auto;padding:24px}a,button{color:#241439;background:#d7f88a;padding:12px 18px;border:0;border-radius:12px;display:inline-block;margin:5px;text-decoration:none;font:inherit}p{line-height:1.6}</style>'
            '<h1>' + escape(title) + '</h1>' + content + '</html>').encode()

class AppHandler(Handler):
    def html(self, title, content, status=200):
        self.reply(status, page(title, content), "text/html; charset=utf-8")

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/bank", "/bank/"):
            return self.reply(200, (ROOT / "bank/flopbank.html").read_bytes(), "text/html; charset=utf-8")
        if music.get(self, url, sys.modules[__name__]):
            return
        return super().do_GET()

    def do_POST(self):
        if music.post(self, urlparse(self.path), sys.modules[__name__]):
            return
        return super().do_POST()

if __name__ == "__main__":
    import sys
    initialize()
    music.initialize(sys.modules[__name__])
    port = int(os.environ.get("PORT", "8000"))
    if "PORT" in os.environ and not DATABASE:
        raise SystemExit("Configure DATABASE_URL para manter os dados na hospedagem.")
    ThreadingHTTPServer(("0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port), AppHandler).serve_forever()

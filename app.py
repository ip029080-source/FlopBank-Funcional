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
PAGES = {'bank/flopbank.html': (ROOT / 'flopbank.html').read_bytes(), 'music/flopmusic.html': (ROOT / 'flopmusic.html').read_bytes(), 'chat/flopchat.html': (ROOT / 'flopchat.html').read_bytes(), 'loja/flopfashion.html': (ROOT / 'flopfashion.html').read_bytes()}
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
                return self.reply(200, PAGES["bank/flopbank.html"], "text/html; charset=utf-8")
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



import json
from html import escape
from urllib.parse import parse_qs, urlencode

PLANS = {"solo": ("Solo", "4,67"), "duo": ("Duo", "6,68"), "family": ("Família", "8,90")}

def music_initialize(bank):
    with bank.database() as db:
        bank.query(db, "CREATE TABLE IF NOT EXISTS music_pedidos (codigo TEXT PRIMARY KEY, plano TEXT NOT NULL, status TEXT NOT NULL)")

def music_get(handler, url, bank):
    path = url.path
    q = parse_qs(url.query)
    if path in ("/music", "/music/"):
        handler.reply(200, bank.PAGES["music/flopmusic.html"], "text/html; charset=utf-8")
    elif path == "/api/music/pedidos":
        with bank.database() as db:
            row = bank.query(db, "SELECT plano,status FROM music_pedidos WHERE codigo=?", (q.get("codigo", [""])[0],)).fetchone()
        if row:
            handler.reply(200, {"plan": row[0], "status": row[1]})
        else:
            handler.reply(404, {"erro": "Pedido não encontrado."})
    elif path == "/bank/planos":
        code = q.get("codigo", [""])[0]
        with bank.database() as db:
            row = bank.query(db, "SELECT plano,status FROM music_pedidos WHERE codigo=?", (code,)).fetchone()
        if not row or row[0] not in PLANS:
            handler.html("Pedido não encontrado", '<a href="/music">Voltar ao FlopMusic</a>', 404)
        elif row[1] == "confirmado":
            back = "/music?" + urlencode({"plano": code})
            handler.html("Pedido confirmado", '<a href="' + escape(back) + '">Voltar ao FlopMusic</a>')
        else:
            name, price = PLANS[row[0]]
            handler.html("FlopBank · Plano " + name, '<p>' + price + ' FLD por dia.</p><p>Confirmação de demonstração. Nenhum saldo será debitado.</p><form method="post" action="/bank/planos/confirmar"><input type="hidden" name="codigo" value="' + escape(code, quote=True) + '"><button>Confirmar demonstração</button></form><a href="/music">Cancelar</a>')
    else:
        return False
    return True

def music_post(handler, url, bank):
    if url.path == "/api/music/pedidos":
        try:
            size = int(handler.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096: raise ValueError()
            data = json.loads(handler.rfile.read(size))
            code, plan = data["code"], data["plan"]
            if not isinstance(code, str) or len(code) > 80 or not code.startswith("FM-") or plan not in PLANS: raise ValueError()
            with bank.database() as db:
                bank.query(db, "INSERT INTO music_pedidos (codigo,plano,status) VALUES (?,?,?)", (code, plan, "pendente"))
            handler.reply(200, {"ok": True})
        except Exception:
            handler.reply(400, {"erro": "Não foi possível criar o pedido."})
    elif url.path == "/bank/planos/confirmar":
        try:
            size = int(handler.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096: raise ValueError()
            code = parse_qs(handler.rfile.read(size).decode()).get("codigo", [""])[0]
            with bank.database() as db:
                result = bank.query(db, "UPDATE music_pedidos SET status=? WHERE codigo=?", ("confirmado", code))
                if result.rowcount != 1: raise ValueError()
            handler.send_response(303)
            handler.send_header("Location", "/music?" + urlencode({"plano": code}))
            handler.end_headers()
        except Exception:
            handler.html("Pedido indisponível", '<a href="/music">Voltar</a>', 400)
    else:
        return False
    return True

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
            return self.reply(200, PAGES["bank/flopbank.html"], "text/html; charset=utf-8")
        if music_get(self, url, sys.modules[__name__]):
            return
        return super().do_GET()

    def do_POST(self):
        if music_post(self, urlparse(self.path), sys.modules[__name__]):
            return
        return super().do_POST()


from urllib.parse import urlencode

CATALOG = {"camisa": ("Camisa Galáxia", 2500), "bolsa": ("Bolsa Flop", 4200), "oculos": ("Óculos Neon", 1800)}

def initialize_extras():
    with database() as db:
        query(db, "CREATE TABLE IF NOT EXISTS chat_sala (id TEXT PRIMARY KEY, nome TEXT NOT NULL, texto TEXT NOT NULL, data TEXT NOT NULL)")
        query(db, "CREATE TABLE IF NOT EXISTS loja_pedidos (codigo TEXT PRIMARY KEY, item TEXT NOT NULL, status TEXT NOT NULL)")

class ConnectedHandler(AppHandler):
    def read_json(self):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 4096: raise ValueError("Pedido inválido.")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict): raise ValueError("Pedido inválido.")
        return data

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        files = {"/chat": "chat/flopchat.html", "/loja": "loja/flopfashion.html"}
        if u.path in files:
            return self.reply(200, PAGES[files[u.path]], "text/html; charset=utf-8")
        if u.path == "/api/chat/sala":
            with database() as db:
                rows = query(db, "SELECT nome,texto,data FROM chat_sala ORDER BY data DESC LIMIT 80").fetchall()
            return self.reply(200, [{"nome": r[0], "texto": r[1], "data": r[2]} for r in reversed(rows)])
        if u.path == "/api/loja/catalogo":
            return self.reply(200, [{"id": k, "nome": v[0], "valor": v[1]} for k,v in CATALOG.items()])
        if u.path == "/bank/loja":
            code = q.get("codigo", [""])[0]
            with database() as db:
                row = query(db, "SELECT item,status FROM loja_pedidos WHERE codigo=?", (code,)).fetchone()
            if not row or row[0] not in CATALOG:
                return self.html("Pedido não encontrado", '<a href="/loja">Voltar à loja</a>', 404)
            name, amount = CATALOG[row[0]]
            if row[1] == "pago":
                return self.html("Compra concluída", '<a href="/loja">Voltar à loja</a>')
            return self.html("Pagar no FlopBank", '<p>' + escape(name) + ' · ' + f'{amount/100:.2f}'.replace('.', ',') + ' FLD</p><p>Dinheiro fictício. Informe o CDP de demonstração.</p><form method="post" action="/bank/loja/pagar"><input type="hidden" name="codigo" value="' + escape(code, quote=True) + '"><input name="cdp" required placeholder="CDP fictício"><button>Confirmar pagamento</button></form><a href="/loja">Cancelar</a>')
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/chat/sala":
                data = self.read_json()
                p = account(data.get("cdp", ""))
                message = str(data.get("texto", "")).strip()
                if not 0 < len(message) <= 500: raise ValueError("Escreva até 500 caracteres.")
                with LOCK, database() as db:
                    query(db, "INSERT INTO chat_sala (id,nome,texto,data) VALUES (?,?,?,?)",
                          (str(uuid.uuid4()), p["nome"], message, datetime.now(timezone.utc).isoformat()))
                return self.reply(200, {"ok": True})
            if path == "/api/loja/pedidos":
                item = self.read_json().get("item")
                if item not in CATALOG: raise ValueError("Produto não encontrado.")
                code = "LOJA-" + uuid.uuid4().hex
                with database() as db:
                    query(db, "INSERT INTO loja_pedidos (codigo,item,status) VALUES (?,?,?)", (code, item, "pendente"))
                return self.reply(200, {"codigo": code, "link": "/bank/loja?" + urlencode({"codigo": code})})
            if path == "/bank/loja/pagar":
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096: raise ValueError("Pedido inválido.")
                form = parse_qs(self.rfile.read(size).decode())
                code = form.get("codigo", [""])[0]
                cdp = normalize(form.get("cdp", [""])[0])
                with LOCK, database() as db:
                    row = query(db, "SELECT item,status FROM loja_pedidos WHERE codigo=?", (code,)).fetchone()
                    if not row or row[0] not in CATALOG or row[1] != "pendente":
                        raise ValueError("Pedido indisponível.")
                    name, amount = CATALOG[row[0]]
                    changed = query(db, "UPDATE contas SET saldo=saldo-? WHERE cdp=? AND saldo>=?", (amount, cdp, amount))
                    if changed.rowcount != 1: raise ValueError("Conta inexistente ou saldo insuficiente.")
                    query(db, "UPDATE loja_pedidos SET status=? WHERE codigo=?", ("pago", code))
                    query(db, "INSERT INTO pox (id,origem,destino,valor,data) VALUES (?,?,?,?,?)",
                          (str(uuid.uuid4()), cdp, "FlopFashion · " + name, amount, datetime.now(timezone.utc).isoformat()))
                return self.html("Pagamento concluído", '<p>Compra fictícia registrada no extrato.</p><a href="/loja">Voltar à loja</a><a href="/">FlopBank</a>')
        except (ValueError, TypeError) as exc:
            return self.reply(400, {"erro": str(exc)})
        return super().do_POST()

if __name__ == "__main__":
    import sys
    initialize()
    music_initialize(sys.modules[__name__])
    initialize_extras()
    port = int(os.environ.get("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port), ConnectedHandler).serve_forever()
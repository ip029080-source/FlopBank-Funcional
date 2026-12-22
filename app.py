import json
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
SHOP = {
    "pizza-tee": ("Camiseta Pizza", 35, ["P", "M", "G", "GG"]),
    "galaxy-leggings": ("Legging Galáxia", 58, ["P", "M", "G", "GG"]),
    "ruby-heels": ("Salto Rubi", 46, ["34", "35", "36", "37", "38", "39"]),
    "tee": ("Camisa Migame", 32, ["P", "M", "G", "GG"]),
    "hoodie": ("Moletom de Picles", 55, ["P", "M", "G", "GG"]),
    "skirt": ("Calça Rosa Geek", 42, ["P", "M", "G"]),
    "jacket": ("Salto Esquilo Unicórnio", 95, ["35", "36", "37", "38", "39", "40"]),
    "tote": ("Bolsa Galinha Dourada", 64, ["Único"]),
    "cap": ("Ponytail de la Grande Pink", 48, ["Único"]),
}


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
        query(db, """CREATE TABLE IF NOT EXISTS geracoes_fld (
            id TEXT PRIMARY KEY, cdp TEXT NOT NULL, valor BIGINT NOT NULL, data TEXT NOT NULL)""")
        query(db, """CREATE TABLE IF NOT EXISTS cofrinhos (
            cdp TEXT PRIMARY KEY, saldo BIGINT NOT NULL)""")
        query(db, """CREATE TABLE IF NOT EXISTS pedidos_flop (
            id TEXT PRIMARY KEY, itens TEXT NOT NULL, total BIGINT NOT NULL,
            estado TEXT NOT NULL, criado_em TEXT NOT NULL,
            pagador TEXT, pago_em TEXT)""")


def now():
    return datetime.now(timezone.utc).isoformat()


def order_id(code):
    code = str(code).strip().upper()
    if code.startswith("FLOPPAY1:"):
        code = code[9:]
    if not re.fullmatch(r"FF-[0-9A-F]{32}", code):
        raise ValueError("Código FlopPay inválido. Copie o código completo da loja.")
    return code


def create_order(data):
    items = data.get("itens")
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        raise ValueError("A sacola precisa ter pelo menos uma peça.")
    lines, total = [], 0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Peça inválida.")
        product = SHOP.get(item.get("id"))
        qty, size = item.get("qty"), item.get("size")
        if not product or size not in product[2] or type(qty) is not int or not 1 <= qty <= 99:
            raise ValueError("Confira as peças e quantidades.")
        name, price, _ = product
        total += price * 100 * qty
        lines.append({"id": item["id"], "nome": name, "size": size,
                      "qty": qty, "valor": price * 100})
    if total > 100000000:
        raise ValueError("O pedido excede o limite da demonstração.")
    ident = "FF-" + uuid.uuid4().hex.upper()
    with LOCK, database() as db:
        query(db, """INSERT INTO pedidos_flop
            (id,itens,total,estado,criado_em) VALUES (?,?,?,'pendente',?)""",
              (ident, json.dumps(lines, ensure_ascii=False), total, now()))
    return get_order(ident)


def get_order(code):
    ident = order_id(code)
    with LOCK, database() as db:
        row = query(db, """SELECT id,itens,total,estado,criado_em,pago_em
            FROM pedidos_flop WHERE id=?""", (ident,)).fetchone()
    if not row:
        raise ValueError("Pedido FlopPay não encontrado.")
    return {"id": row[0], "codigo": "FLOPPAY1:" + row[0], "loja": "FlopFashion",
            "itens": json.loads(row[1]), "total": row[2], "estado": row[3],
            "criado_em": row[4], "pago_em": row[5]}


def pay_order(data):
    ident = order_id(data.get("codigo", ""))
    payer = normalize(data.get("cdp", ""))
    with LOCK, database() as db:
        row = query(db, "SELECT total,estado FROM pedidos_flop WHERE id=?", (ident,)).fetchone()
        if not row:
            raise ValueError("Pedido FlopPay não encontrado.")
        amount, status = row
        if status != "pendente":
            raise ValueError("Este pedido já foi pago.")
        stamp = now()
        changed = query(db, """UPDATE pedidos_flop SET estado='pago',pagador=?,pago_em=?
            WHERE id=? AND estado='pendente'""", (payer, stamp, ident))
        if changed.rowcount != 1:
            raise ValueError("Este pedido já foi pago.")
        debit = query(db, "UPDATE contas SET saldo=saldo-? WHERE cdp=? AND saldo>=?",
                      (amount, payer, amount))
        if debit.rowcount != 1:
            raise ValueError("Conta inexistente ou saldo insuficiente.")
    return get_order(ident)


def treasury():
    with LOCK, database() as db:
        row = query(db, """SELECT COALESCE(SUM(total),0),COUNT(*)
            FROM pedidos_flop WHERE estado='pago'""").fetchone()
    return {"saldo": int(row[0]), "compras": int(row[1])}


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
        ident, stamp = str(uuid.uuid4()), now()
        query(db, "INSERT INTO pox (id,origem,destino,valor,data) VALUES (?,?,?,?,?)",
              (ident, origin, target, amount, stamp))
        sender = query(db, "SELECT nome FROM contas WHERE cdp=?", (origin,)).fetchone()[0]
        receiver = query(db, "SELECT nome FROM contas WHERE cdp=?", (target,)).fetchone()[0]
    return {"ok": True, "comprovante": {
         "id": ident, "nome_origem": sender, "nome_destino": receiver, "valor": amount, "data": stamp
    }}


def savings(data):
    cdp = normalize(data.get("cdp", ""))
    amount, action = data.get("valor"), data.get("acao")
    if type(amount) is not int or not 0 < amount <= 100000000 or action not in ("guardar", "retirar"):
        raise ValueError("Confira o valor e a operação do cofrinho.")
    with LOCK, database() as db:
        if not query(db, "SELECT cdp FROM contas WHERE cdp=?", (cdp,)).fetchone():
            raise ValueError("Perfil não encontrado.")
        query(db, "INSERT INTO cofrinhos (cdp,saldo) VALUES (?,0) ON CONFLICT(cdp) DO NOTHING", (cdp,))
        if action == "guardar":
            changed = query(db, "UPDATE contas SET saldo=saldo-? WHERE cdp=? AND saldo>=?", (amount, cdp, amount))
            if changed.rowcount != 1:
                raise ValueError("Saldo disponível insuficiente.")
            query(db, "UPDATE cofrinhos SET saldo=saldo+? WHERE cdp=?", (amount, cdp))
        else:
            changed = query(db, "UPDATE cofrinhos SET saldo=saldo-? WHERE cdp=? AND saldo>=?", (amount, cdp, amount))
            if changed.rowcount != 1:
                raise ValueError("Saldo do cofrinho insuficiente.")
            query(db, "UPDATE contas SET saldo=saldo+? WHERE cdp=?", (amount, cdp))
    return {"ok": True}


def generate_fld(data):
    cdp = normalize(data.get("cdp", ""))
    quantity = data.get("quantidade")
    if type(quantity) is not int or not 1 <= quantity <= 10000:
        raise ValueError("Escolha entre 1 e 10.000 FLD.")
    amount = quantity * 100
    with LOCK, database() as db:
        updated = query(db, "UPDATE contas SET saldo=saldo+? WHERE cdp=?", (amount, cdp))
        if updated.rowcount != 1:
            raise ValueError("Perfil não encontrado.")
        query(db, "INSERT INTO geracoes_fld (id,cdp,valor,data) VALUES (?,?,?,?)",
              (str(uuid.uuid4()), cdp, amount, now()))
    return {"ok": True}


def account(cdp):
    cdp = normalize(cdp)
    with LOCK, database() as db:
        row = query(db, "SELECT cdp,nome,email,saldo,cartao FROM contas WHERE cdp=?", (cdp,)).fetchone()
        if not row:
            raise ValueError("CDP não encontrado nesta demonstração.")
        movements = query(db, """SELECT p.id,p.origem,p.destino,p.valor,p.data,
            remetente.nome,recebedor.nome FROM pox p
            LEFT JOIN contas remetente ON remetente.cdp=p.origem
            LEFT JOIN contas recebedor ON recebedor.cdp=p.destino
            WHERE p.origem=? OR p.destino=? ORDER BY p.data DESC LIMIT 100""", (cdp, cdp)).fetchall()
        saved = query(db, "SELECT saldo FROM cofrinhos WHERE cdp=?", (cdp,)).fetchone()
        purchases = query(db, """SELECT id,total,pago_em FROM pedidos_flop
            WHERE pagador=? AND estado='pago' ORDER BY pago_em DESC LIMIT 100""", (cdp,)).fetchall()
        grants = query(db, """SELECT valor,data FROM geracoes_fld
            WHERE cdp=? ORDER BY data DESC LIMIT 100""", (cdp,)).fetchall()
    entries = [dict(zip(("id", "origem", "destino", "valor", "data", "nome_origem", "nome_destino"), m)) for m in movements]
    entries.extend({"origem": cdp, "destino": "Tesouro FlopBank", "valor": p[1],
                    "data": p[2], "tipo": "compra", "referencia": p[0]} for p in purchases)
    entries.extend({"tipo": "geracao", "valor": g[0], "data": g[1]} for g in grants)
    entries.sort(key=lambda m: m["data"], reverse=True)
    return {"cdp": row[0], "nome": row[1], "email": row[2], "saldo": row[3],
            "cartao": bool(row[4]), "cofrinho": int(saved[0]) if saved else 0, "movimentos": entries[:100]}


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
            if url.path in ("/loja", "/loja/"):
                return self.reply(200, (ROOT / "loja.html").read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/pedido":
                return self.reply(200, get_order(parse_qs(url.query).get("codigo", [""])[0]))
            if url.path == "/api/tesouro":
                return self.reply(200, treasury())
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
            actions = {"/api/criar": create, "/api/pox": transfer, "/api/cartao": request_card,
                       "/api/pedidos": create_order, "/api/pagar": pay_order, "/api/gerar-fld": generate_fld, "/api/cofrinho": savings}
            if self.path not in actions:
                return self.reply(404, {"erro": "Página não encontrada."})
            return self.reply(200, actions[self.path](data))
        except (ValueError, TypeError) as exc:
            return self.reply(400, {"erro": str(exc)})
        except Exception:
            return self.reply(500, {"erro": "Não foi possível concluir a operação."})


if __name__ == "__main__":
    if "PORT" in os.environ and not DATABASE:
        raise SystemExit("Configure DATABASE_URL para manter os dados na hospedagem.")
    initialize()
    port = int(os.environ.get("PORT", "8000"))
    print(f"FlopBank na porta {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port), Handler).serve_forever()

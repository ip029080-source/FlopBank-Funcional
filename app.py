from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode
from html import escape
import os
import json

ROOT = Path(__file__).resolve().parent

def load_bank():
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
    from types import SimpleNamespace
    return SimpleNamespace(**locals())

def load_chat():
    import base64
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
    DATABASE_URL = os.environ.get("DATABASE_URL")
    LOCK = threading.Lock()


    def stamp():
        return datetime.now(timezone.utc).isoformat()


    @contextmanager
    def database():
        if DATABASE_URL:
            import psycopg
            db = psycopg.connect(DATABASE_URL)
        else:
            db = sqlite3.connect(ROOT / "flopchat.db")
        try:
            with db:
                yield db
        finally:
            db.close()


    def query(db, sql, args=()):
        return db.execute(sql.replace("?", "%s") if DATABASE_URL else sql, args)


    def initialize():
        with database() as db:
            for sql in [
                """CREATE TABLE IF NOT EXISTS fc_profiles (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, seen TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS fc_profile_details (
                    profile TEXT PRIMARY KEY, cdp TEXT UNIQUE NOT NULL, email TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS fc_profile_style (
                    profile TEXT PRIMARY KEY, bio TEXT NOT NULL, photo TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS fc_nicknames (
                    owner TEXT NOT NULL, target TEXT NOT NULL, nickname TEXT NOT NULL,
                    PRIMARY KEY(owner,target))""",
                """CREATE TABLE IF NOT EXISTS fc_rooms (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
                    pair_key TEXT UNIQUE, updated TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS fc_members (
                    room TEXT NOT NULL, profile TEXT NOT NULL, PRIMARY KEY (room,profile))""",
                """CREATE TABLE IF NOT EXISTS fc_messages (
                    id TEXT PRIMARY KEY, room TEXT NOT NULL, sender TEXT NOT NULL,
                    body TEXT NOT NULL, created TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS fc_message_status (
                    message TEXT PRIMARY KEY, edited TEXT, deleted INTEGER NOT NULL DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS fc_hidden_messages (
                    message TEXT NOT NULL, profile TEXT NOT NULL, PRIMARY KEY(message,profile))""",
                """CREATE TABLE IF NOT EXISTS fc_forwards (message TEXT PRIMARY KEY)""",
                """CREATE TABLE IF NOT EXISTS fc_replies (
                    message TEXT PRIMARY KEY, parent TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS fc_media (
                    message TEXT PRIMARY KEY, kind TEXT NOT NULL, data TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS fc_reactions (
                    message TEXT NOT NULL, profile TEXT NOT NULL, emoji TEXT NOT NULL,
                    PRIMARY KEY(message,profile,emoji))""",
                """CREATE TABLE IF NOT EXISTS fc_pins (
                    profile TEXT NOT NULL, room TEXT NOT NULL, PRIMARY KEY(profile,room))""",
                """CREATE TABLE IF NOT EXISTS fc_reads (
                    room TEXT NOT NULL, profile TEXT NOT NULL, seen TEXT NOT NULL, PRIMARY KEY(room,profile))""",
            ]:
                query(db, sql)


    def profile_exists(db, profile):
        return query(db, "SELECT id FROM fc_profiles WHERE id=?", (profile,)).fetchone()


    def profile_cards(db):
        rows = query(db, """SELECT p.id,p.name,p.seen,s.bio,s.photo FROM fc_profiles p
            LEFT JOIN fc_profile_style s ON s.profile=p.id ORDER BY p.name""").fetchall()
        return [{"id": i, "name": n, "seen": t, "bio": b or "", "photo": f or ""} for i, n, t, b, f in rows]


    def state(profile):
        with LOCK, database() as db:
            if not profile_exists(db, profile):
                raise ValueError("Escolha um perfil para continuar.")
            query(db, "UPDATE fc_profiles SET seen=? WHERE id=?", (stamp(), profile))
            people = profile_cards(db)
            rooms = query(db, """SELECT r.id,r.title,r.kind,r.updated FROM fc_rooms r
                JOIN fc_members m ON m.room=r.id WHERE m.profile=? ORDER BY r.updated DESC""",
                          (profile,)).fetchall()
            result = []
            pins = {r[0] for r in query(db, "SELECT room FROM fc_pins WHERE profile=?", (profile,)).fetchall()}
            for room, title, kind, updated in rooms:
                members = query(db, """SELECT p.id,p.name FROM fc_profiles p
                    JOIN fc_members m ON m.profile=p.id WHERE m.room=? ORDER BY p.name""", (room,)).fetchall()
                last = query(db, """SELECT m.body,m.created,m.id,m.sender,COALESCE(s.deleted,0)
                    FROM fc_messages m LEFT JOIN fc_message_status s ON s.message=m.id
                    WHERE m.room=? AND NOT EXISTS (SELECT 1 FROM fc_hidden_messages h
                    WHERE h.message=m.id AND h.profile=?) ORDER BY m.created DESC LIMIT 1""",
                             (room, profile)).fetchone()
                if kind == "direct":
                    title = next((n for i, n in members if i != profile), title)
                result.append({"id": room, "title": title, "kind": kind, "updated": updated,
                               "pinned": room in pins,
                               "members": [{"id": i, "name": n} for i, n in members],
                               "last": ("Mensagem apagada" if last[4] else last[0]) if last else "",
                               "last_id": last[2] if last else None,
                               "last_sender": last[3] if last else None})
            details = query(db, "SELECT cdp,email FROM fc_profile_details WHERE profile=?", (profile,)).fetchone()
            nicknames = query(db, "SELECT target,nickname FROM fc_nicknames WHERE owner=?", (profile,)).fetchall()
        return {"profiles": people, "rooms": result,
                "nicknames": dict(nicknames),
                "details": {"cdp": details[0], "email": details[1]} if details else {}}


    def create_profile(data):
        name = str(data.get("name", "")).strip()
        digits = re.sub(r"\D", "", str(data.get("cdp", "")))
        email = str(data.get("email", "")).strip()
        if not 1 <= len(name) <= 40:
            raise ValueError("Informe um nome de até 40 caracteres.")
        if len(digits) != 11 or not 3 <= len(email) <= 120 or "@" not in email:
            raise ValueError("Informe um CDP fictício de 11 dígitos e um e-mail fictício.")
        cdp = f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
        ident = str(uuid.uuid4())
        with LOCK, database() as db:
            if query(db, "SELECT profile FROM fc_profile_details WHERE cdp=?", (cdp,)).fetchone():
                raise ValueError("Esse CDP já está cadastrado no FlopChat.")
            query(db, "INSERT INTO fc_profiles (id,name,seen) VALUES (?,?,?)", (ident, name, stamp()))
            query(db, "INSERT INTO fc_profile_details (profile,cdp,email) VALUES (?,?,?)", (ident, cdp, email))
        return {"id": ident, "name": name}


    def profiles():
        with LOCK, database() as db:
            return profile_cards(db)


    def update_profile(data):
        profile = str(data.get("profile", ""))
        name = str(data.get("name", "")).strip()
        bio = str(data.get("bio", "")).strip()
        photo = str(data.get("photo", ""))
        if not 1 <= len(name) <= 40 or len(bio) > 160:
            raise ValueError("Informe um nome de até 40 caracteres e uma bio de até 160.")
        if photo and (not photo.startswith("data:image/jpeg;base64,") or len(photo) > 500000):
            raise ValueError("Escolha uma foto menor.")
        with LOCK, database() as db:
            if not profile_exists(db, profile):
                raise ValueError("Perfil não encontrado.")
            query(db, "UPDATE fc_profiles SET name=? WHERE id=?", (name, profile))
            query(db, """INSERT INTO fc_profile_style (profile,bio,photo) VALUES (?,?,?)
                ON CONFLICT(profile) DO UPDATE SET bio=excluded.bio,photo=excluded.photo""", (profile, bio, photo))
        return {"ok": True}


    def set_nickname(data):
        owner, target = str(data.get("owner", "")), str(data.get("target", ""))
        nickname = str(data.get("nickname", "")).strip()
        if len(nickname) > 40 or owner == target:
            raise ValueError("Escolha um apelido de até 40 caracteres.")
        with LOCK, database() as db:
            if not profile_exists(db, owner) or not profile_exists(db, target):
                raise ValueError("Perfil não encontrado.")
            if nickname:
                query(db, """INSERT INTO fc_nicknames (owner,target,nickname) VALUES (?,?,?)
                    ON CONFLICT(owner,target) DO UPDATE SET nickname=excluded.nickname""", (owner, target, nickname))
            else:
                query(db, "DELETE FROM fc_nicknames WHERE owner=? AND target=?", (owner, target))
        return {"ok": True}


    def find_profile(data):
        digits = re.sub(r"\D", "", str(data.get("cdp", "")))
        if len(digits) != 11:
            raise ValueError("Informe os 11 dígitos do CDP.")
        cdp = f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
        with LOCK, database() as db:
            row = query(db, """SELECT p.id,p.name,s.bio,s.photo FROM fc_profile_details d
                JOIN fc_profiles p ON p.id=d.profile LEFT JOIN fc_profile_style s ON s.profile=p.id
                WHERE d.cdp=?""", (cdp,)).fetchone()
        if not row:
            raise ValueError("Nenhum perfil encontrado para esse CDP.")
        return {"id": row[0], "name": row[1], "bio": row[2] or "", "photo": row[3] or ""}


    def create_room(data):
        owner = str(data.get("profile", ""))
        others = data.get("members", [])
        kind = data.get("kind")
        if not isinstance(others, list) or not all(isinstance(i, str) for i in others):
            raise ValueError("Escolha os participantes.")
        members = sorted(set([owner] + others))
        if kind not in ("direct", "group") or not 2 <= len(members) <= 50:
            raise ValueError("Escolha pelo menos outro participante.")
        if kind == "direct" and len(members) != 2:
            raise ValueError("Escolha uma pessoa para a conversa.")
        title = str(data.get("title", "")).strip() if kind == "group" else "Conversa"
        if not 1 <= len(title) <= 60:
            raise ValueError("Informe um nome de grupo de até 60 caracteres.")
        pair = "|".join(members) if kind == "direct" else None
        with LOCK, database() as db:
            if any(not profile_exists(db, i) for i in members):
                raise ValueError("Participante não encontrado.")
            if pair:
                existing = query(db, "SELECT id FROM fc_rooms WHERE pair_key=?", (pair,)).fetchone()
                if existing:
                    return {"id": existing[0]}
            ident = str(uuid.uuid4())
            query(db, "INSERT INTO fc_rooms (id,title,kind,pair_key,updated) VALUES (?,?,?,?,?)",
                  (ident, title, kind, pair, stamp()))
            for member in members:
                query(db, "INSERT INTO fc_members (room,profile) VALUES (?,?)", (ident, member))
        return {"id": ident}


    def messages(profile, room):
        with LOCK, database() as db:
            if not query(db, "SELECT profile FROM fc_members WHERE room=? AND profile=?", (room, profile)).fetchone():
                raise ValueError("Conversa não encontrada.")
            rows = query(db, """SELECT m.id,m.sender,m.body,m.created,s.edited,COALESCE(s.deleted,0),
                CASE WHEN f.message IS NULL THEN 0 ELSE 1 END,
                p.id,p.sender,p.body,COALESCE(ps.deleted,0),ph.message,media.kind FROM fc_messages m
                LEFT JOIN fc_message_status s ON s.message=m.id
                LEFT JOIN fc_forwards f ON f.message=m.id
                LEFT JOIN fc_replies r ON r.message=m.id
                LEFT JOIN fc_messages p ON p.id=r.parent
                LEFT JOIN fc_message_status ps ON ps.message=p.id
                LEFT JOIN fc_hidden_messages ph ON ph.message=p.id AND ph.profile=?
                LEFT JOIN fc_media media ON media.message=m.id
                WHERE m.room=? AND NOT EXISTS (SELECT 1 FROM fc_hidden_messages h
                WHERE h.message=m.id AND h.profile=?) ORDER BY m.created DESC LIMIT 200""",
                         (profile, room, profile)).fetchall()
            reactions = {}
            for ident, who, emoji in query(db, """SELECT x.message,x.profile,x.emoji FROM fc_reactions x
                JOIN fc_messages m ON m.id=x.message WHERE m.room=?""", (room,)).fetchall():
                reactions.setdefault(ident, []).append({"profile": who, "emoji": emoji})
            read_times = [(who, time) for who, time in query(db, "SELECT profile,seen FROM fc_reads WHERE room=?", (room,)).fetchall()]
        return [{"id": i, "sender": p, "body": "" if deleted else b, "created": t,
                 "edited": edited, "deleted": bool(deleted), "forwarded": bool(forwarded),
                 "media": {"kind": kind, "url": f"/api/media?id={i}&profile={profile}"} if kind and not deleted else None,
                 "reactions": reactions.get(i, []) if not deleted else [],
                 "read": any(who != p and time >= t for who, time in read_times),
                 "reply": {"id": parent, "sender": sender,
                           "body": "Mensagem indisponível" if gone or hidden else quote} if parent else None}
                for i, p, b, t, edited, deleted, forwarded, parent, sender, quote, gone, hidden, kind in reversed(rows)]


    def send(data):
        room, profile = str(data.get("room", "")), str(data.get("profile", ""))
        body = str(data.get("body", "")).strip()
        if not 1 <= len(body) <= 2000:
            raise ValueError("Escreva uma mensagem de até 2.000 caracteres.")
        ident, created = str(uuid.uuid4()), stamp()
        with LOCK, database() as db:
            if not query(db, "SELECT profile FROM fc_members WHERE room=? AND profile=?", (room, profile)).fetchone():
                raise ValueError("Conversa não encontrada.")
            parent = data.get("reply_to")
            if parent and not query(db, """SELECT m.id FROM fc_messages m
                LEFT JOIN fc_message_status s ON s.message=m.id
                WHERE m.id=? AND m.room=? AND COALESCE(s.deleted,0)=0""", (parent, room)).fetchone():
                raise ValueError("A mensagem original não está disponível.")
            query(db, "INSERT INTO fc_messages (id,room,sender,body,created) VALUES (?,?,?,?,?)",
                  (ident, room, profile, body, created))
            if parent:
                query(db, "INSERT INTO fc_replies (message,parent) VALUES (?,?)", (ident, parent))
            if data.get("forwarded"):
                query(db, "INSERT INTO fc_forwards (message) VALUES (?)", (ident,))
            media = data.get("media")
            if data.get("media_from"):
                source = query(db, """SELECT f.kind,f.data FROM fc_media f JOIN fc_messages m ON m.id=f.message
                    JOIN fc_members member ON member.room=m.room AND member.profile=?
                    LEFT JOIN fc_message_status s ON s.message=m.id
                    WHERE m.id=? AND COALESCE(s.deleted,0)=0""", (profile, data["media_from"])).fetchone()
                if not source:
                    raise ValueError("Mídia original indisponível.")
                media = {"kind": source[0], "data": source[1]}
            if media:
                kind, content = media.get("kind"), str(media.get("data", ""))
                prefix = "data:image/jpeg;base64," if kind == "photo" else "data:audio/"
                if kind not in ("photo", "audio") or not content.startswith(prefix) or len(content) > 28000000:
                    raise ValueError("Arquivo muito grande ou formato indisponível.")
                query(db, "INSERT INTO fc_media (message,kind,data) VALUES (?,?,?)", (ident, kind, content))
            query(db, "UPDATE fc_rooms SET updated=? WHERE id=?", (created, room))
        return {"id": ident}


    def get_media(ident, profile):
        with LOCK, database() as db:
            row = query(db, """SELECT f.data FROM fc_media f JOIN fc_messages m ON m.id=f.message
                JOIN fc_members member ON member.room=m.room AND member.profile=?
                LEFT JOIN fc_message_status s ON s.message=m.id
                WHERE m.id=? AND COALESCE(s.deleted,0)=0""", (profile, ident)).fetchone()
        if not row:
            raise ValueError("Mídia indisponível.")
        header, encoded = row[0].split(",", 1)
        return base64.b64decode(encoded), header[5:].split(";")[0]


    def message_action(data):
        ident, profile, action = str(data.get("id", "")), str(data.get("profile", "")), data.get("action")
        if action not in ("hide", "delete", "edit"):
            raise ValueError("Ação inválida.")
        with LOCK, database() as db:
            row = query(db, """SELECT m.room,m.sender,COALESCE(s.deleted,0) FROM fc_messages m
                LEFT JOIN fc_message_status s ON s.message=m.id WHERE m.id=?""", (ident,)).fetchone()
            if not row or not query(db, "SELECT profile FROM fc_members WHERE room=? AND profile=?",
                                    (row[0], profile)).fetchone():
                raise ValueError("Mensagem não encontrada.")
            if action == "hide":
                query(db, """INSERT INTO fc_hidden_messages (message,profile) VALUES (?,?)
                    ON CONFLICT(message,profile) DO NOTHING""", (ident, profile))
            else:
                if row[1] != profile or row[2]:
                    raise ValueError("Esta mensagem não pode ser alterada.")
                if action == "delete":
                    query(db, "UPDATE fc_messages SET body='' WHERE id=?", (ident,))
                    query(db, """INSERT INTO fc_message_status (message,deleted) VALUES (?,1)
                        ON CONFLICT(message) DO UPDATE SET deleted=1""", (ident,))
                else:
                    body = str(data.get("body", "")).strip()
                    if not 1 <= len(body) <= 2000:
                        raise ValueError("Escreva uma mensagem de até 2.000 caracteres.")
                    query(db, "UPDATE fc_messages SET body=? WHERE id=?", (body, ident))
                    query(db, """INSERT INTO fc_message_status (message,edited,deleted) VALUES (?,?,0)
                        ON CONFLICT(message) DO UPDATE SET edited=excluded.edited""", (ident, stamp()))
        return {"ok": True}


    def reaction(data):
        ident, profile, emoji = str(data.get("id", "")), str(data.get("profile", "")), str(data.get("emoji", ""))
        if emoji not in ("❤️", "👍", "😂", "😮", "😢", "🔥"):
            raise ValueError("Reação indisponível.")
        with LOCK, database() as db:
            row = query(db, "SELECT room FROM fc_messages WHERE id=?", (ident,)).fetchone()
            if not row or not query(db, "SELECT profile FROM fc_members WHERE room=? AND profile=?", (row[0], profile)).fetchone():
                raise ValueError("Mensagem não encontrada.")
            existing = query(db, "SELECT message FROM fc_reactions WHERE message=? AND profile=? AND emoji=?",
                             (ident, profile, emoji)).fetchone()
            if existing:
                query(db, "DELETE FROM fc_reactions WHERE message=? AND profile=? AND emoji=?", (ident, profile, emoji))
            else:
                query(db, "INSERT INTO fc_reactions (message,profile,emoji) VALUES (?,?,?)", (ident, profile, emoji))
        return {"ok": True}


    def pin(data):
        profile, room = str(data.get("profile", "")), str(data.get("room", ""))
        with LOCK, database() as db:
            if not query(db, "SELECT profile FROM fc_members WHERE room=? AND profile=?", (room, profile)).fetchone():
                raise ValueError("Conversa não encontrada.")
            query(db, "DELETE FROM fc_pins WHERE profile=? AND room=?", (profile, room))
            if data.get("pinned"):
                query(db, "INSERT INTO fc_pins (profile,room) VALUES (?,?)", (profile, room))
        return {"ok": True}


    def mark_read(data):
        profile, room = str(data.get("profile", "")), str(data.get("room", ""))
        with LOCK, database() as db:
            if not query(db, "SELECT profile FROM fc_members WHERE room=? AND profile=?", (room, profile)).fetchone():
                raise ValueError("Conversa não encontrada.")
            query(db, """INSERT INTO fc_reads (room,profile,seen) VALUES (?,?,?)
                ON CONFLICT(room,profile) DO UPDATE SET seen=excluded.seen""", (room, profile, stamp()))
        return {"ok": True}


    def search_messages(data):
        profile, room = str(data.get("profile", "")), str(data.get("room", ""))
        term = str(data.get("query", "")).strip().lower()
        if not term or len(term) > 100:
            return []
        with LOCK, database() as db:
            if not query(db, "SELECT profile FROM fc_members WHERE room=? AND profile=?", (room, profile)).fetchone():
                raise ValueError("Conversa não encontrada.")
            rows = query(db, """SELECT m.id,m.body,m.created FROM fc_messages m
                LEFT JOIN fc_message_status s ON s.message=m.id
                WHERE m.room=? AND COALESCE(s.deleted,0)=0 AND LOWER(m.body) LIKE ?
                AND NOT EXISTS (SELECT 1 FROM fc_hidden_messages h WHERE h.message=m.id AND h.profile=?)
                ORDER BY m.created DESC LIMIT 100""", (room, "%" + term + "%", profile)).fetchall()
        return [{"id": i, "body": b, "created": t} for i, b, t in rows]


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
            args = parse_qs(url.query)
            try:
                if url.path == "/":
                    return self.reply(200, (ROOT / "chat.html").read_bytes(), "text/html; charset=utf-8")
                if url.path == "/api/state":
                    return self.reply(200, state(args.get("profile", [""])[0]))
                if url.path == "/api/profiles":
                    return self.reply(200, profiles())
                if url.path == "/api/messages":
                    return self.reply(200, messages(args.get("profile", [""])[0], args.get("room", [""])[0]))
                if url.path == "/api/media":
                    content, mime = get_media(args.get("id", [""])[0], args.get("profile", [""])[0])
                    return self.reply(200, content, mime)
                return self.reply(404, {"error": "Página não encontrada."})
            except ValueError as exc:
                return self.reply(400, {"error": str(exc)})
            except Exception:
                return self.reply(500, {"error": "Não foi possível carregar a conversa."})

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                limit = 28500000 if self.path == "/api/send" else 700000 if self.path == "/api/profile-update" else 16000
                if not 0 < size <= limit:
                    raise ValueError("Pedido inválido.")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Pedido inválido.")
                action = {"/api/profile": create_profile, "/api/room": create_room, "/api/send": send,
                          "/api/message-action": message_action, "/api/profile-update": update_profile,
                          "/api/nickname": set_nickname, "/api/reaction": reaction, "/api/pin": pin,
                          "/api/read": mark_read, "/api/search": search_messages,
                          "/api/find-profile": find_profile}.get(self.path)
                if not action:
                    return self.reply(404, {"error": "Página não encontrada."})
                return self.reply(200, action(data))
            except (ValueError, TypeError) as exc:
                return self.reply(400, {"error": str(exc)})
            except Exception:
                return self.reply(500, {"error": "Não foi possível concluir a operação."})
    from types import SimpleNamespace
    return SimpleNamespace(**locals())


bank = load_bank()
chat = load_chat()

PLANS = {"solo": ("Solo", "4,67"), "duo": ("Duo", "6,68"), "family": ("Família", "8,90")}


import time
import logging
import threading
from datetime import datetime

DAY = 86400

def initialize_cycles(bank):
    with bank.database() as db:
        bank.query(db, """CREATE TABLE IF NOT EXISTS music_ciclos (
            codigo TEXT PRIMARY KEY, proxima BIGINT NOT NULL, estado TEXT NOT NULL)""")
        rows = bank.query(db, "SELECT codigo,data FROM music_assinaturas").fetchall()
        for code, stamp in rows:
            if not bank.query(db, "SELECT codigo FROM music_ciclos WHERE codigo=?", (code,)).fetchone():
                try:
                    due = max(int(datetime.fromisoformat(stamp).timestamp()) + DAY, int(time.time()) + DAY)
                except ValueError:
                    due = int(time.time()) + DAY
                bank.query(db, "INSERT INTO music_ciclos (codigo,proxima,estado) VALUES (?,?,?) ON CONFLICT (codigo) DO NOTHING",
                           (code, due, "ativa"))

def charge_due(bank):
    now = int(time.time())
    with bank.database() as db:
        due = bank.query(db, """SELECT c.codigo,c.proxima,a.cdp,a.valor FROM music_ciclos c
            JOIN music_assinaturas a ON a.codigo=c.codigo
            WHERE c.estado='ativa' AND c.proxima<=?""", (now,)).fetchall()
    for code, next_due, cdp, amount in due:
        # One transaction per subscription. The conditional update also coordinates server instances.
        with bank.LOCK, bank.database() as db:
            current = next_due
            while current <= now:
                claim = bank.query(db, """UPDATE music_ciclos SET proxima=?
                    WHERE codigo=? AND proxima=? AND estado='ativa'""", (current + DAY, code, current))
                if claim.rowcount != 1:
                    break
                debit = bank.query(db, "UPDATE contas SET saldo=saldo-? WHERE cdp=? AND saldo>=?", (amount, cdp, amount))
                if debit.rowcount != 1:
                    bank.query(db, "UPDATE music_ciclos SET estado='saldo_insuficiente' WHERE codigo=?", (code,))
                    break
                stamp = bank.now()
                bank.query(db, "INSERT INTO pox (id,origem,destino,valor,data) VALUES (?,?,?,?,?)",
                           (str(bank.uuid.uuid4()), cdp, "FlopMusic", amount, stamp))
                current += DAY

def start_billing(bank):
    def run():
        while True:
            try:
                charge_due(bank)
            except Exception:
                logging.exception("Falha ao processar cobranças do Music")
            time.sleep(60)
    threading.Thread(target=run, daemon=True, name="music-billing").start()

def music_initialize(bank):
    with bank.database() as db:
        bank.query(db, "CREATE TABLE IF NOT EXISTS music_pedidos (codigo TEXT PRIMARY KEY, plano TEXT NOT NULL, status TEXT NOT NULL)")
        bank.query(db, """CREATE TABLE IF NOT EXISTS music_assinaturas (
            codigo TEXT PRIMARY KEY, cdp TEXT NOT NULL, plano TEXT NOT NULL,
            valor BIGINT NOT NULL, data TEXT NOT NULL)""")


def music_get(handler, url, bank):
    path = url.path
    q = parse_qs(url.query)
    if path in ("/music", "/music/"):
        handler.reply(200, (bank.ROOT / "flopmusic.html").read_bytes(), "text/html; charset=utf-8")
    elif path == "/api/music/assinaturas":
        try:
            cdp = bank.normalize(q.get("cdp", [""])[0])
            with bank.database() as db:
                rows = bank.query(db, """SELECT a.codigo,a.plano,a.valor,a.data,c.proxima,c.estado FROM music_assinaturas a
                    JOIN music_ciclos c ON c.codigo=a.codigo WHERE a.cdp=? ORDER BY a.data DESC""", (cdp,)).fetchall()
                older = bank.query(db, "SELECT valor,data FROM pox WHERE origem=? AND destino=? ORDER BY data DESC", (cdp, "FlopMusic")).fetchall()
            dates = {r[3] for r in rows}
            items = [{"codigo":r[0],"plano":r[1],"nome":PLANS.get(r[1], ("FlopMusic",))[0],"valor":r[2],"data":r[3],"proxima":r[4],"estado":r[5]} for r in rows]
            items.extend({"nome":"FlopMusic · pagamento anterior","valor":r[0],"data":r[1]} for r in older if r[1] not in dates)
            handler.reply(200, items)
        except ValueError as exc:
            handler.reply(400, {"erro":str(exc)})
    elif path == "/api/music/pedidos":
        with bank.database() as db:
            row = bank.query(db, "SELECT p.plano,p.status,c.estado FROM music_pedidos p LEFT JOIN music_ciclos c ON c.codigo=p.codigo WHERE p.codigo=?", (q.get("codigo", [""])[0],)).fetchone()
        if not row or row[0] not in PLANS:
            handler.reply(404, {"erro": "Assinatura não encontrada."})
        else:
            handler.reply(200, {"plan": row[0], "status": row[1], "nome": PLANS[row[0]][0],
                                "valor": {"solo": 467, "duo": 668, "family": 890}[row[0]], "assinatura_estado": row[2]})
    elif path == "/bank/planos":
        handler.send_response(303)
        handler.send_header("Location", "/bank?" + urlencode({"assinatura": q.get("codigo", [""])[0]}))
        handler.end_headers()
    else:
        return False
    return True

def music_post(handler, url, bank):
    if url.path == "/api/music/cancelar":
        try:
            size = int(handler.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096: raise ValueError("Pedido inválido.")
            data = json.loads(handler.rfile.read(size))
            cdp = bank.normalize(data.get("cdp", ""))
            code = data.get("codigo", "")
            with bank.LOCK, bank.database() as db:
                row = bank.query(db, "SELECT cdp FROM music_assinaturas WHERE codigo=?", (code,)).fetchone()
                if not row or row[0] != cdp: raise ValueError("Assinatura não encontrada.")
                bank.query(db, "UPDATE music_ciclos SET estado='cancelada' WHERE codigo=?", (code,))
            handler.reply(200, {"ok": True})
        except (ValueError, TypeError) as exc:
            handler.reply(400, {"erro": str(exc)})
        return True
    if url.path not in ("/api/music/pedidos", "/api/music/pagar"):
        return False
    try:
        size = int(handler.headers.get("Content-Length", "0"))
        if not 0 < size <= 4096: raise ValueError("Pedido inválido.")
        data = json.loads(handler.rfile.read(size))
        code = data.get("code", data.get("codigo", ""))
        if not isinstance(code, str) or len(code) > 80 or not code.startswith("FM-"):
            raise ValueError("Código inválido.")
        if url.path == "/api/music/pedidos":
            plan = data.get("plan")
            if plan not in PLANS: raise ValueError("Plano inválido.")
            with bank.database() as db:
                bank.query(db, "INSERT INTO music_pedidos (codigo,plano,status) VALUES (?,?,?)", (code, plan, "pendente"))
            handler.reply(200, {"ok": True})
        else:
            payer = bank.normalize(data.get("cdp", ""))
            with bank.LOCK, bank.database() as db:
                row = bank.query(db, "SELECT p.plano,p.status,c.estado FROM music_pedidos p LEFT JOIN music_ciclos c ON c.codigo=p.codigo WHERE p.codigo=?", (code,)).fetchone()
                if not row or row[0] not in PLANS: raise ValueError("Assinatura não encontrada.")
                if row[1] != "pendente": raise ValueError("Esta assinatura já foi paga.")
                amount = {"solo": 467, "duo": 668, "family": 890}[row[0]]
                changed = bank.query(db, "UPDATE music_pedidos SET status='confirmado' WHERE codigo=? AND status='pendente'", (code,))
                if changed.rowcount != 1: raise ValueError("Assinatura indisponível.")
                debit = bank.query(db, "UPDATE contas SET saldo=saldo-? WHERE cdp=? AND saldo>=?", (amount, payer, amount))
                if debit.rowcount != 1: raise ValueError("Conta inexistente ou saldo insuficiente.")
                stamp = bank.now()
                bank.query(db, "INSERT INTO pox (id,origem,destino,valor,data) VALUES (?,?,?,?,?)",
                           (str(bank.uuid.uuid4()), payer, "FlopMusic", amount, stamp))
                bank.query(db, "INSERT INTO music_assinaturas (codigo,cdp,plano,valor,data) VALUES (?,?,?,?,?)",
                           (code, payer, row[0], amount, stamp))
                bank.query(db, "INSERT INTO music_ciclos (codigo,proxima,estado) VALUES (?,?,?)",
                           (code, int(time.time()) + DAY, "ativa"))
            handler.reply(200, {"ok": True, "valor": amount, "plan": row[0]})
    except (ValueError, TypeError, KeyError) as exc:
        handler.reply(400, {"erro": str(exc)})
    except Exception:
        handler.reply(500, {"erro": "Não foi possível concluir o pedido."})
    return True

def page(title, content):
    return ('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>' + escape(title) + '</title><style>body{font:17px system-ui;background:#20152e;color:#f5eaff;max-width:680px;margin:8vh auto;padding:24px}a,button{color:#241439;background:#d7f88a;padding:12px 18px;border:0;border-radius:12px;display:inline-block;margin:5px;text-decoration:none;font:inherit}p{line-height:1.6}</style>'
            '<h1>' + escape(title) + '</h1>' + content + '</html>').encode()

class Handler(BaseHTTPRequestHandler):
    reply = bank.Handler.reply

    def html(self, title, content, status=200):
        self.reply(status, page(title, content), "text/html; charset=utf-8")

    def dispatch(self, method):
        url = urlparse(self.path)
        if url.path in ("/chat", "/chat/") and method == "GET":
            return self.reply(200, (ROOT / "chat.html").read_bytes(), "text/html; charset=utf-8")
        if url.path.startswith("/chat/api/"):
            original = self.path
            self.path = self.path[len("/chat"):]
            try:
                return getattr(chat.Handler, "do_" + method)(self)
            finally:
                self.path = original
        if method == "GET" and music_get(self, url, bank):
            return
        if method == "POST" and music_post(self, url, bank):
            return
        if url.path in ("/bank", "/bank/") and method == "GET":
            original = self.path
            self.path = "/"
            try:
                return bank.Handler.do_GET(self)
            finally:
                self.path = original
        return getattr(bank.Handler, "do_" + method)(self)

    def do_GET(self):
        return self.dispatch("GET")

    def do_POST(self):
        return self.dispatch("POST")

if __name__ == "__main__":
    bank.initialize()
    chat.initialize()
    music_initialize(bank)
    initialize_cycles(bank)
    start_billing(bank)
    port = int(os.environ.get("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port), Handler).serve_forever()

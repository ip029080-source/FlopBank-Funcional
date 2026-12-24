import json
from html import escape
from urllib.parse import parse_qs, urlencode

PLANS = {"solo": ("Solo", "4,67"), "duo": ("Duo", "6,68"), "family": ("Família", "8,90")}

def initialize(bank):
    with bank.database() as db:
        bank.query(db, "CREATE TABLE IF NOT EXISTS music_pedidos (codigo TEXT PRIMARY KEY, plano TEXT NOT NULL, status TEXT NOT NULL)")

def get(handler, url, bank):
    path = url.path
    q = parse_qs(url.query)
    if path in ("/music", "/music/"):
        handler.reply(200, (bank.ROOT / "music/flopmusic.html").read_bytes(), "text/html; charset=utf-8")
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

def post(handler, url, bank):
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

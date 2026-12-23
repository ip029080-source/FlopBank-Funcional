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
                return self.reply(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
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


if __name__ == "__main__":
    initialize()
    port = int(os.environ.get("PORT", "8000"))
    print(f"FlopChat na porta {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port), Handler).serve_forever()

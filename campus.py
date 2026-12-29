"""Shared Mini App chat. Only random public handles leave the normal chat API."""
import asyncio
import contextlib
import hashlib
import json
import re
import secrets
import sqlite3
import time
import unicodedata
from aiohttp import web
from telegram.error import TelegramError

OWNER_CHECK = "379c3a2ef84a83e7b90f5aa91f17ccbeda87675591e1aefcadd95ff821a95088"


def nick_key(name):
    folded = unicodedata.normalize("NFKC", name).casefold()
    visible = ''.join(c for c in folded if unicodedata.category(c) != 'Cf'
                      and c not in '\ufe0e\ufe0f\u034f\u3164\u1160')
    return ' '.join(visible.split())


def migrate_names(q):
    if 'nick_key' not in {col[0] for col in q("SELECT * FROM campus_users LIMIT 0").description}:
        q("ALTER TABLE campus_users ADD COLUMN nick_key TEXT NOT NULL DEFAULT ''")
        # Prefer an explicitly saved name. Keep all existing distinct names reserved.
        rows = list(q("SELECT tag,nick FROM campus_users ORDER BY CASE WHEN edited>0 THEN 0 ELSE 1 END,edited,tag"))
        reserved = {nick_key(name) for _,name in rows}
        used = set()
        for tag,name in rows:
            key = nick_key(name)
            if not key or key in used:
                base = name if key else 'Гость'
                number = 2
                while True:
                    suffix = ' ' + str(number)
                    # Keep the new nickname editable even for non-BMP characters.
                    prefix = base.encode('utf-16-le')[:2*(24-len(suffix))].decode('utf-16-le','ignore')
                    name = prefix.rstrip() + suffix
                    key = nick_key(name)
                    if key not in reserved and key not in used:
                        break
                    number += 1
            used.add(key)
            q("UPDATE campus_users SET nick=?,nick_key=? WHERE tag=?", (name,key,tag))
        q("UPDATE campus_state SET rev=rev+1 WHERE id=1")
    q("CREATE UNIQUE INDEX IF NOT EXISTS campus_nick_unique ON campus_users(nick_key)")


def create_member(q, uid):
    animal = secrets.choice(('Стриж','Панда','Енот','Кот','Кит','Сова','Лис','Шмель'))
    tag = secrets.token_hex(8)
    for attempt in range(12):
        number = str(secrets.randbelow(900)+100) if attempt < 4 else secrets.token_hex(5)
        name = animal + ' ' + number
        result = q("INSERT INTO campus_users(uid,tag,nick,nick_key,photo) VALUES(?,?,?,?,'') ON CONFLICT(nick_key) DO NOTHING",
                   (uid,tag,name,nick_key(name)))
        if result.rowcount:
            return tag,0,0
    raise web.HTTPServiceUnavailable(text="Не удалось подобрать ник. Зайди ещё раз.")


RETENTION = 7 * 86400


def purge(store):
    with store.transaction() as q:
        q("DELETE FROM campus_deleted WHERE removed<=?", (int(time.time())-RETENTION,))


def init(store):
    with store.transaction() as q:
        q("""CREATE TABLE IF NOT EXISTS campus_users(
             uid TEXT PRIMARY KEY, tag TEXT UNIQUE NOT NULL, nick TEXT NOT NULL,
             photo TEXT NOT NULL, sent BIGINT NOT NULL DEFAULT 0, edited BIGINT NOT NULL DEFAULT 0)""")
        auto = "BIGSERIAL PRIMARY KEY" if store.url else "INTEGER PRIMARY KEY AUTOINCREMENT"
        q(f"CREATE TABLE IF NOT EXISTS campus_posts(mid {auto}, author TEXT NOT NULL, body TEXT NOT NULL, ts BIGINT NOT NULL)")
        q("CREATE TABLE IF NOT EXISTS campus_state(id INTEGER PRIMARY KEY, rev BIGINT NOT NULL)")
        q("INSERT INTO campus_state VALUES(1,0) ON CONFLICT(id) DO NOTHING")
        migrate_names(q)
        q(f"""CREATE TABLE IF NOT EXISTS campus_deleted(
            id {auto}, nick TEXT NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL,
            sent BIGINT NOT NULL, removed BIGINT NOT NULL, moderated INTEGER NOT NULL)""")
        q("CREATE INDEX IF NOT EXISTS campus_expiry ON campus_deleted(removed)")
    purge(store)


def clean(value, size):
    if not isinstance(value, str) or any(unicodedata.category(c) in ('Cs','Cf','Cc') and c not in '\n\t\u200d' for c in value):
        raise web.HTTPBadRequest(text="Убери специальные символы.")
    text = ' '.join(value.split())
    if not 1 <= len(text) <= size or not any(unicodedata.category(c)[0] in 'LNSP' for c in text):
        raise web.HTTPBadRequest(text=f"Введи от 1 до {size} символов.")
    return text


def execute(store, uid, owner, data):
    action = data.get("action", "read")
    now = int(time.time())
    with store.transaction() as q:
        record = q("SELECT body FROM profiles WHERE uid=?", (uid,)).fetchone()
        rec = json.loads(record[0]) if record else {}
        if rec.get("blocked") or str(rec.get("chat_id")) != uid:
            raise web.HTTPForbidden(text="Для входа нужен доступ к боту. Нажми /start в личном чате.")
        if action == "archive":
            if not owner:
                raise web.HTTPForbidden(text="Только для владельца.")
            before = data.get("before")
            if before is None:
                before = 2**53
            if type(before) is not int or not 0 < before <= 2**53:
                raise web.HTTPBadRequest()
            rows = list(q("""SELECT id,nick,author,body,sent,removed,moderated
                             FROM campus_deleted WHERE removed>? AND id<?
                             ORDER BY id DESC LIMIT 26""", (now-RETENTION,before)))
            return dict(rows=rows[:25],more=len(rows)>25)
        if action == "contact":
            if not owner:
                raise web.HTTPForbidden(text="Только для владельца.")
            target = data.get("tag")
            if not isinstance(target, str) or not re.fullmatch('[a-f0-9]{16}',target):
                raise web.HTTPBadRequest()
            row = q("SELECT uid FROM campus_users WHERE tag=?", (target,)).fetchone()
            if not row:
                raise web.HTTPNotFound()
            return row[0]
        me = q("SELECT tag,sent,edited FROM campus_users WHERE uid=?", (uid,)).fetchone()
        if not me:
            me = create_member(q,uid)
        tag,sent,edited = me
        if action == "profile":
            if now-edited < 2:
                raise web.HTTPTooManyRequests(text="Подожди пару секунд.")
            name = clean(data.get("name"),24)
            photo = data.get("photo","")
            # A fixed 56x56 RGB thumbnail, no file metadata, URLs or markup.
            if not isinstance(photo,str) or (photo and not re.fullmatch(r"[a-zA-Z0-9+/]{12544}",photo)):
                raise web.HTTPBadRequest(text="Выбери другое фото.")
            key = nick_key(name)
            if not key:
                raise web.HTTPBadRequest(text="Укажи видимый ник.")
            conflict = sqlite3.IntegrityError
            if store.url:
                from psycopg.errors import UniqueViolation
                conflict = UniqueViolation
            try:
                q("UPDATE campus_users SET nick=?,nick_key=?,photo=?,edited=? WHERE tag=?", (name,key,photo,now,tag))
            except conflict:
                raise web.HTTPConflict(text="Этот ник уже занят. Выбери другой.") from None
        elif action == "send":
            if now-sent < 3:
                raise web.HTTPTooManyRequests(text="Между сообщениями нужно 3 секунды.")
            body = clean(data.get("text"),500)
            q("UPDATE campus_users SET sent=? WHERE tag=?", (now,tag))
            q("INSERT INTO campus_posts(author,body,ts) VALUES(?,?,?)", (tag,body,now))
            q("DELETE FROM campus_posts WHERE mid <= (SELECT MAX(mid)-1000 FROM campus_posts)")
        elif action == "delete":
            mid = data.get("mid")
            if type(mid) is not int or not 0 < mid < 2**53:
                raise web.HTTPBadRequest()
            result = q("""INSERT INTO campus_deleted(nick,author,body,sent,removed,moderated)
                          SELECT u.nick,p.author,p.body,p.ts,?,CASE WHEN p.author=? THEN 0 ELSE 1 END
                          FROM campus_posts p JOIN campus_users u ON u.tag=p.author
                          WHERE p.mid=? AND (p.author=? OR ?=1)""", (now,tag,mid,tag,int(owner)))
            if not result.rowcount or not q("DELETE FROM campus_posts WHERE mid=?", (mid,)).rowcount:
                raise web.HTTPForbidden(text="Сообщение уже удалено или нет доступа.")
        elif action != "read":
            raise web.HTTPBadRequest()
        if action != "read":
            q("UPDATE campus_state SET rev=rev+1 WHERE id=1")
        rev = q("SELECT rev FROM campus_state WHERE id=1").fetchone()[0]
        if action == "read" and data.get("rev")==rev:
            return dict(same=True)
        posts = list(q("SELECT mid,author,body,ts FROM campus_posts ORDER BY mid DESC LIMIT 60"))[::-1]
        tags = {tag,*(p[1] for p in posts)}
        people = {t:dict(name=name,photo=photo) for t,name,photo in q(
            "SELECT tag,nick,photo FROM campus_users WHERE tag IN ("+','.join('?'*len(tags))+")",tuple(tags))}
        return dict(mine=tag,owner=owner,people=people,posts=posts,rev=rev)


def mount(app,b,identify,url,bot):
    async def setup(app):
        await b.db(init,b.store)
    app.on_startup.append(setup)

    async def expiry(app):
        async def run():
            while True:
                await asyncio.sleep(900)
                try:
                    await b.db(purge,b.store)
                except Exception as exc:
                    b.report_error("Чат · очистка архива · " + type(exc).__name__)
        task = asyncio.create_task(run())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    app.cleanup_ctx.append(expiry)

    async def chat(req):
        if req.content_type!='application/json' or req.headers.get('Origin',url)!=url:
            raise web.HTTPForbidden()
        try:
            data=await req.json()
            if not isinstance(data,dict) or not isinstance(data.get('auth'),str):
                raise ValueError()
        except (ValueError,UnicodeError):
            raise web.HTTPBadRequest()
        uid=identify(data['auth'],b.BOT_TOKEN)
        if not uid:
            raise web.HTTPUnauthorized(text="Открой чат через Telegram.")
        owner=b.owner_id()==uid and hashlib.sha256(uid.encode()).hexdigest()==OWNER_CHECK
        result=await b.db(execute,b.store,uid,owner,data)
        if data.get('action')=='contact':
            username=None
            if bot:
                try:
                    username=(await bot.get_chat(int(result))).username
                except TelegramError as exc:
                    b.report_error("Чат · профиль Telegram · " + type(exc).__name__)
            return web.json_response(dict(id=result,username=username))
        return web.json_response(result)
    app.router.add_post('/api/campus',chat)


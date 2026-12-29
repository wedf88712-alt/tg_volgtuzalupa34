"""VolgGTU Mini App. Public timetable; signed Telegram sessions for all profile operations."""

import asyncio
import hmac
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl
from uuid import uuid4

from aiohttp import web
from telegram import MenuButtonWebApp, WebAppInfo
from telegram.error import TelegramError

URL = "https://bot-1795892302-4389-dolmat.bothost.tech"
ROOT = Path(__file__).parent


def identify(raw, token):
    if not raw:
        return None
    try:
        pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=24)
        data = dict(pairs)
        if len(pairs) != len(data):
            raise ValueError
        signature = data.pop("hash")
        check = "\n".join(f"{key}={data[key]}" for key in sorted(data))
        key = hmac.digest(b"WebAppData", token.encode(), "sha256")
        expected = hmac.new(key, check.encode(), "sha256").hexdigest()
        if (
            not hmac.compare_digest(signature, expected)
            or not -60 <= time.time() - int(data["auth_date"]) <= 3600
        ):
            raise ValueError
        uid = str(json.loads(data["user"])["id"])
        if not re.fullmatch(r"[1-9]\d{0,15}", uid):
            raise ValueError
        return uid
    except (ValueError, TypeError, KeyError):
        raise web.HTTPUnauthorized(text="Открой приложение заново через Telegram.")


def create_app(info, b, bot=None):
    @web.middleware
    async def guard(req, handler):
        try:
            resp = await handler(req)
        except web.HTTPException as err:
            resp = web.Response(status=err.status, text=err.text)
        except Exception as exc:
            b.report_error("Mini App · запрос · " + type(exc).__name__)
            raise
        if resp.status >= 500:
            b.report_error(f"Mini App · HTTP {resp.status}")
        resp.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; frame-src https://yandex.ru; img-src 'self' blob: data:; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'",
            }
        )
        return resp

    app = web.Application(client_max_size=24576, middlewares=[guard])
    for name, mime, path in [
        ("index.html", "text/html", "/"),
        ("app.css", "text/css", "/app.css"),
        ("trip.js", "application/javascript", "/trip.js"),
        ("campus.js", "application/javascript", "/campus.js"),
        ("app.js", "application/javascript", "/app.js"),
    ]:
        content = (ROOT / name).read_text(encoding="utf-8-sig")

        async def asset(req, content=content, mime=mime):
            return web.Response(text=content, content_type=mime)

        app.router.add_get(path, asset)

    logo = (ROOT / "logo.png").read_bytes()

    async def brand_logo(req):
        return web.Response(body=logo, content_type="image/png")

    app.router.add_get("/logo.png", brand_logo)

    def now():
        return datetime.now(b.TZ)

    async def index(req):
        parsed = info["parsed"]
        return web.json_response(
            dict(
                botName=bot.username if bot else "",
                groups=parsed["groups"],
                teachers=sorted(parsed["teachers"]),
                examOnly=sorted(
                    n
                    for n, gs in parsed["teachers"].items()
                    if not gs and n in parsed.get("teacher_exams", {})
                ),
                unlinked={
                    n: sorted(gs)
                    for n, gs in parsed.get("mentions", {}).items()
                    if not parsed["teachers"].get(n)
                },
                exams=sorted({n for groups in info["exams"].values() for n in groups}),
                today=now().date().isoformat(),
                loaded=info.get("loaded", now()).strftime("%d.%m · %H:%M"),
            )
        )

    async def week(req):
        parsed = info["parsed"]
        group = req.query.get("g", "")
        teacher = req.query.get("t", "")
        if teacher:
            groups = parsed["teachers"].get(teacher)
        else:
            groups = [group] if group in parsed["groups"] else None
        if groups is None:
            raise web.HTTPNotFound()
        try:
            start = datetime.strptime(req.query["d"], "%Y-%m-%d").replace(tzinfo=b.TZ)
            if abs((start - now()).days) > 730:
                raise ValueError
        except (KeyError, ValueError):
            raise web.HTTPBadRequest()
        days = []
        for i in range(7):
            day = start + timedelta(days=i)
            lessons = {}
            label = ""
            for g in sorted(groups):
                label = label or b.resolve_week_key(parsed, day, g)
                for item in b.get_active_lessons_for_date(parsed, g, day):
                    if teacher and teacher not in b.teacher_names(item):
                        continue
                    a, z = b.lesson_bounds(day, item)
                    room, staff = [], []
                    for v in item["meta"]:
                        (room if b.is_hall(v) or re.search(r"\d", v) else staff).append(v)
                    key = (a, z, item["kind"], item["subject"], tuple(room), tuple(staff), item["subgroup"])
                    card = lessons.setdefault(
                        key,
                        dict(
                            start=a.strftime("%H:%M"),
                            end=z.strftime("%H:%M"),
                            kind=item["kind"],
                            title=item["subject"],
                            room=", ".join(room),
                            teacher=", ".join(staff),
                            sub=item["subgroup"],
                            groups=[],
                        ),
                    )
                    if g not in card["groups"]:
                        card["groups"].append(g)
            days.append(
                dict(
                    day=day.date().isoformat(),
                    label=label,
                    items=sorted(lessons.values(), key=lambda x: x["start"]),
                )
            )
        return web.json_response(days)

    async def staff_exams(req):
        entries = info["parsed"].get("teacher_exams", {}).get(req.query.get("t"), {})
        return web.json_response(
            [
                [date, clock, title, room, ", ".join(sorted(groups))]
                for (date, clock, title, room), groups in sorted(entries.items())
            ]
        )

    app.router.add_get("/api/staff-exams", staff_exams)

    async def exams(req):
        group = req.query.get("g", "")
        keys = {b.search_key(n.split("(")[0]) for n in group.split(",")}
        events = set()
        for groups in info["exams"].values():
            for n, items in groups.items():
                if b.search_key(n) in keys:
                    events.update(tuple(x) for x in items)
        return web.json_response(sorted(events))

    async def profile(req):
        if req.content_type != "application/json" or req.headers.get("Origin", URL) != URL:
            raise web.HTTPForbidden()
        try:
            data = await req.json()
            if not isinstance(data, dict) or not isinstance(data.get("auth"), str):
                raise ValueError
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest()
        uid = identify(data["auth"], b.BOT_TOKEN)
        if not uid:
            raise web.HTTPUnauthorized()
        async with b.user_lock(uid):
            users = await b.db(b.store.users, uid)
            rec = users.get(uid, {})
            if rec.get("blocked") or str(rec.get("chat_id")) != uid:
                raise web.HTTPForbidden(text="Сначала напиши /start боту в личном чате.")
            parsed = info["parsed"]
            action = data.get("action", "read")
            if action != "read":
                if b.too_fast(uid, asyncio.get_running_loop().time()):
                    raise web.HTTPTooManyRequests(text="Слишком часто. Подожди пару секунд.")
                g = data.get("group")
                if not isinstance(g, str) or g not in parsed["groups"]:
                    raise web.HTTPBadRequest()
                if action == "group":
                    sub = data.get("sub")
                    if sub not in (None, 1, 2) or isinstance(sub, bool):
                        raise web.HTTPBadRequest()
                    rec.update(group=g, subgroup=sub, awaiting_time=False, awaiting_sem_note=None)
                    rec.pop("input_mode", None)
                    rec.pop("last_bot_message_ids", None)
                elif g != rec.get("group"):
                    raise web.HTTPConflict(text="Группа изменилась. Открой приложение заново.")
                elif action == "note":
                    title = data.get("title")
                    text = data.get("text")
                    due = data.get("due", "")
                    if (
                        title not in parsed["group_subjects"].get(g, [])
                        or not isinstance(text, str)
                        or not 1 <= len(text.strip()) <= 500
                    ):
                        raise web.HTTPBadRequest()
                    if due:
                        try:
                            date = datetime.strptime(due, "%Y-%m-%d").date()
                            if date < now().date() or date.isoformat() != due:
                                raise ValueError
                        except (TypeError, ValueError):
                            raise web.HTTPBadRequest(text="Выбери сегодняшнюю или будущую дату.")
                    notes = rec.setdefault("sem_notes", {}).setdefault(g, {}).setdefault(title, [])
                    if len(notes) >= 100:
                        raise web.HTTPBadRequest(text="У этого предмета уже 100 заметок.")
                    notes.append(dict(id=uuid4().hex, text=text.strip(), due=due) if due else text.strip())
                elif action == "delete":
                    title, pos = data.get("title"), data.get("position")
                    if not isinstance(title, str) or type(pos) is not int or pos < 0:
                        raise web.HTTPBadRequest()
                    subjects = rec.get("sem_notes", {}).get(g, {})
                    notes = subjects.get(title, [])
                    if (
                        not isinstance(notes, list)
                        or pos >= len(notes)
                        or "expected" not in data
                        or notes[pos] != data["expected"]
                    ):
                        raise web.HTTPConflict(text="Список изменился. Открой заметки заново.")
                    notes.pop(pos)
                    if not notes:
                        del subjects[title]
                elif action in ("done", "undo"):
                    match = next(
                        (
                            x
                            for notes in rec.get("sem_notes", {}).get(g, {}).values()
                            for x in notes
                            if isinstance(x, dict) and x.get("id") and x["id"] == data.get("id")
                        ),
                        None,
                    )
                    if not match:
                        raise web.HTTPNotFound()
                    match["done"] = action == "done"
                else:
                    raise web.HTTPBadRequest()
                rec["last_seen"] = b.epoch()
                await b.db(b.store.save, users)
            g = rec.get("group")
            return web.json_response(
                dict(
                    group=g,
                    sub=rec.get("subgroup"),
                    subjects=parsed["group_subjects"].get(g, []),
                    notes=rec.get("sem_notes", {}).get(g, {}),
                )
            )

    import campus
    campus.mount(app,b,identify,URL,bot)
    import transport
    transport.mount(app, now, identify, b.BOT_TOKEN, b.report_error)
    app.router.add_get("/api/catalog", index)
    app.router.add_get("/api/week", week)
    app.router.add_get("/api/exams", exams)
    app.router.add_post("/api/me", profile)
    return app


INTRO = (
    "🎓 Шарага · Расписание ВолгГТУ\n\n"
    "Пары, аудитории, экзамены и дорога до университета — в одном Mini App.\n\n"
    "Нажми «Запустить», затем «Открыть Mini App» и выбери свою группу."
)


async def install_intro(bot, b):
    # Publish once, preserving later edits in BotFather.
    for lang in ("", "ru"):
        key = "welcome_description_v1_" + (lang or "default")
        try:
            if await b.db(b.store.get, key):
                continue
            opts = {"language_code":lang} if lang else {}
            if (await bot.get_my_description(**opts)).description != INTRO:
                await bot.set_my_description(description=INTRO, **opts)
            if (await bot.get_my_description(**opts)).description == INTRO:
                await b.db(b.store.put, key, True)
                print("Mini App · описание подтверждено " + (lang or "default"), flush=True)
        except Exception as exc:
            b.report_error("Mini App · описание · " + type(exc).__name__)


async def start(app, b):
    runner = web.AppRunner(create_app(app.bot_data, b, app.bot), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT") or 3000)).start()
    app.bot_data["web_runner"] = runner
    print("Mini App · сервер запущен", flush=True)
    try:
        await app.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Mini App", web_app=WebAppInfo(URL))
        )
        print("Mini App · кнопка Telegram установлена", flush=True)
    except TelegramError as exc:
        b.report_error("Mini App · кнопка · " + type(exc).__name__)


    if app.bot.username.lower() == b.TARGET:
        await install_intro(app.bot, b)


async def stop(app):
    if runner := app.bot_data.get("web_runner"):
        await runner.cleanup()


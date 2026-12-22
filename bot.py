from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from email.utils import formatdate
from io import BytesIO
import httpx
import asyncio
import sys
import mini
from telegram import WebAppInfo
import logging
from storage import Store
from contextlib import nullcontext
from collections import Counter, OrderedDict
from telegram.ext import AIORateLimiter
import zipfile
from functools import wraps
from pathlib import Path
from uuid import uuid4
import hashlib
import html
import json
import os
import re
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo

import xlrd
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
BOT_DIR = os.path.dirname(os.path.abspath(__file__))
EXCEL_FILE = os.path.join(BOT_DIR, "ОН_ФТКМ_3 курс(3).xls")
DATA = Path(os.environ.get("DATA_DIR") or Path(BOT_DIR) / "data")
store = Store(DATA, os.getenv("BOT_DATABASE_URL", "").strip())
db = asyncio.to_thread
DEFAULT_SEND_TIME_STR = "07:30"
ADMIN_USERNAME = "vipkaza_x"
TZ = ZoneInfo("Europe/Volgograd")

DAYS_RU = [
    "ПОНЕДЕЛЬНИК",
    "ВТОРНИК",
    "СРЕДА",
    "ЧЕТВЕРГ",
    "ПЯТНИЦА",
    "СУББОТА",
    "ВОСКРЕСЕНЬЕ",
]

MONTHS_GENITIVE = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}

MONTH_COL_MAP = {9: 0, 10: 1, 11: 2, 12: 3}

PAIR_TIMES = {
    "1-2": "8.30-10.00",
    "3-4": "10.10-11.40",
    "5-6": "11.50-13.20",
    "7-8": "13.40-15.10",
    "9-10": "15.20-16.50",
    "11-12": "17.00-18.30",
    "13-14": "18.35-20.00",
    "15-16": "20.05-21.30",
}

DATE_TOKEN_RE = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})\.?(?!\d)")
DATE_RANGE_RE = re.compile(
    r"(?:с\s*)?(\d{1,2})[./](\d{1,2})\.?\s*(?:по|-|–|—)\s*(\d{1,2})[./](\d{1,2})\.?",
    flags=re.IGNORECASE,
)


def parse_time_str(val: str | None) -> time | None:
    if not val:
        return None
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(val))
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return time(hour=hour, minute=minute)
    return None


def format_time_str(t: time) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"


def format_ru_date_with_weekday(dt: datetime) -> str:
    weekday_lower = DAYS_RU[dt.weekday()].lower()
    month_word = MONTHS_GENITIVE.get(dt.month, "")
    return f"{weekday_lower} {dt.day} {month_word}".strip()


def normalize_pair_key(raw_label: str) -> str:
    digits = re.findall(r"\d+", raw_label)
    if len(digits) >= 2:
        return f"{int(digits[0])}-{int(digits[1])}"
    return " ".join(str(raw_label).split())


def _iter_dates_in_range(d1: int, m1: int, d2: int, m2: int, year: int = 2026) -> list[tuple[int, int]]:
    res: list[tuple[int, int]] = []
    try:
        start_dt = datetime(year, m1, d1)
        end_dt = datetime(year, m2, d2)
    except ValueError:
        return res
    if end_dt < start_dt:
        return res
    cur = start_dt
    while cur <= end_dt:
        pair = (cur.day, cur.month)
        if pair not in res:
            res.append(pair)
        cur += timedelta(days=1)
    return res


def extract_explicit_dates(text: str) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []

    for m in DATE_RANGE_RE.finditer(text):
        d1, m1, d2, m2 = (
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            int(m.group(4)),
        )
        for pair in _iter_dates_in_range(d1, m1, d2, m2):
            if pair not in found:
                found.append(pair)

    for m in DATE_TOKEN_RE.finditer(text):
        day_num, month_num = int(m.group(1)), int(m.group(2))
        if 1 <= day_num <= 31 and 1 <= month_num <= 12:
            pair = (day_num, month_num)
            if pair not in found:
                found.append(pair)

    return found


SUBJECT_ALIASES = {
    "МЕТАЛОВЕДЕНИЕ СВАРКИ": "МЕТАЛЛОВЕДЕНИЕ СВАРКИ",
    "МЕТАЛЛУРГИЧЕСКИЕ ПРОЦЕССЫ В СВАРКИ": "МЕТАЛЛУРГИЧЕСКИЕ ПРОЦЕССЫ В СВАРКЕ",
    "ТЕПЛОВЫЕ ПРОЦЕССЫ В СВАРКИ": "ТЕПЛОВЫЕ ПРОЦЕССЫ В СВАРКЕ",
    "ЛИТ. СПЛАВЫ И ПЛАВКА": "ЛИТЕЙНЫЕ СПЛАВЫ И ПЛАВКА",
    "ТЕПЛОТЕХНИКА МЕТАЛЛ. АГРЕГАТОВ": "ТЕПЛОТЕХНИКА МЕТАЛЛУРГИЧЕСКИХ АГРЕГАТОВ",
    "ЭКОЛОГИЧЕСКАЯ ПРОБЛЕМА МП": "ЭКОЛОГИЧЕСКИЕ ПРОБЛЕМЫ МП",
    "ЭКОЛОГИЧЕСКАЯ ПРОБЛЕМА ЛП": "ЭКОЛОГИЧЕСКИЕ ПРОБЛЕМЫ ЛП",
    "МЕТРОЛОГИЯ": "МЕТРОЛОГИЯ, СТАНДАРТИЗАЦИЯ И СЕРТИФИКАЦИЯ",
    "ЭЛЕКТРОНИКА И ЭЛЕКТРОТЕХНИКА": "ЭЛЕКТРОТЕХНИКА И ЭЛЕКТРОНИКА",
    "ТЕХНОЛОГИЧЕСКИЕ ИЗМЕРЕНИЯ И ПРИБОРЫ": "ТЕХНОЛОГИЧЕСКИЕ ИЗМЕРЕНИЯ И ПРИБОРЫ В МЕТАЛЛУРГИИ",
}


def subject_key(group, title):
    return hashlib.md5(f"{group}::{title}".encode()).hexdigest()[:10]


def merge_subject_notes(groups):
    for notes in groups.values():
        if not isinstance(notes, dict):
            continue
        for alias, title in SUBJECT_ALIASES.items():
            if alias in notes and isinstance(notes[alias], list):
                notes.setdefault(title, []).extend(notes.pop(alias))


def get_user_record(users: dict, uid: str, chat_id: int | None = None) -> dict:
    rec = users.get(uid)
    if not isinstance(rec, dict):
        rec = {}
    if chat_id is not None:
        rec["chat_id"] = chat_id
    if "send_time" not in rec:
        rec["send_time"] = DEFAULT_SEND_TIME_STR
    if "awaiting_time" not in rec:
        rec["awaiting_time"] = False
    if "awaiting_sem_note" not in rec:
        rec["awaiting_sem_note"] = None
    if not isinstance(rec.get("sem_notes"), dict):
        rec["sem_notes"] = {}
    merge_subject_notes(rec["sem_notes"])
    if not isinstance(rec.get("last_bot_message_ids"), list):
        rec["last_bot_message_ids"] = []
    return rec


async def delete_message_safe(bot, chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


def cell_text(sheet, row, col):
    value = sheet.cell_value(row, col)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def subject_title(value):
    letters = re.sub(r"[^А-Яа-яЁёA-Za-z]", "", value)
    return len(letters) >= 5 and letters[:5].isupper()


def read_lesson(sheet, row, col, right, slots, index, group_left, group_right, shared, pair_col=5):
    subject = cell_text(sheet, row, col)
    sport = subject == "ФИЗИЧЕСКАЯ КУЛЬТУРА"
    left = max(col, group_left) if sport else col
    stop = min(right, group_right) if sport else right
    last = index
    # Some entries put dates and the teacher in the next pair's rows.
    if index + 1 < len(slots):
        second = slots[index + 1]
        continuation = [cell_text(sheet, r, c) for r in range(second, second + 3) for c in range(left, stop)]
        if any(v and v not in {".", "`"} for v in continuation) and not any(
            subject_title(v) for v in continuation
        ):
            last += 1
    first_hour = int(normalize_pair_key(cell_text(sheet, row, pair_col)).split("-")[0])
    last_hour = int(normalize_pair_key(cell_text(sheet, slots[last], pair_col)).split("-")[1])
    meta = []
    dates = []
    kind = "Практика"
    if shared:
        kind = "Лекция"
    if sport:
        kind = "Физкультура"
    for r in range(row, slots[last] + 3):
        for c in range(left, stop):
            v = cell_text(sheet, r, c)
            if not v or v in {".", "`", subject} or re.fullmatch(r"[12] пп", v):
                continue
            hours = re.fullmatch(r"(\d+)-(\d+)\s+часы", v)
            if hours:
                first_hour, last_hour = map(int, hours.groups())
            elif v.lower() in {"лек.", "сем."}:
                kind = "Практика" if v.lower() == "лек." else "Семинар"
            elif DATE_TOKEN_RE.search(v):
                dates.append((c, extract_explicit_dates(v)))
            elif v not in meta:
                meta.append(v)
    half = (col - group_left) // 2 + 1 if right - col == 2 else None
    base = dict(subject=subject, first=first_hour, last=last_hour, kind=kind, meta=meta)
    if len(dates) == 2 and dates[0][0] != dates[1][0]:
        return [dict(base, subgroup=(c - group_left) // 2 + 1, dates=days) for c, days in dates]
    return [dict(base, subgroup=half, dates=[d for _, days in dates for d in days])]


CATALOG = "https://www.vstu.ru/student/raspisaniya/zanyatiy/index.php?dep="
DEPARTMENTS = "ftkm fevt fat fastiv ftpp feu htf mag vkf mmf fpik asp".split()


class WorkbookLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        url = urlparse(urljoin(CATALOG, href))
        if url.hostname in ("www.vstu.ru", "vstu.ru") and url.path.lower().endswith((".xls", ".xlsx")):
            self.links.append(url._replace(scheme="https", fragment="").geturl())


class ModernSheet:
    def __init__(self, sheet):
        self.sheet = sheet
        self.nrows, self.ncols = sheet.max_row, sheet.max_column
        self.merged_cells = [
            (m.min_row - 1, m.max_row, m.min_col - 1, m.max_col) for m in sheet.merged_cells.ranges
        ]

    def cell_value(self, row, col):
        value = self.sheet.cell(row + 1, col + 1).value
        if isinstance(value, int):
            return float(value)
        return "" if value is None else value


def collect_sheets(raw):
    if raw.startswith(b"PK"):
        import openpyxl

        book = openpyxl.load_workbook(BytesIO(raw), data_only=True)
        try:
            for sheet in book.worksheets:
                if sheet.sheet_state == "visible":
                    yield ModernSheet(sheet)
        finally:
            book.close()
    else:
        book = xlrd.open_workbook(file_contents=raw, formatting_info=True)
        try:
            yield from book.sheets()
        finally:
            book.release_resources()


def merge_catalog(catalog, part):
    groups = catalog.setdefault("groups", [])
    for group in part["groups"]:
        if not part["group_subjects"][group]:
            continue
        if group not in groups:
            groups.append(group)
        for key in ("data", "subject_index", "group_subjects"):
            catalog.setdefault(key, {})[group] = part[key][group]
        catalog.setdefault("calendars", {})[group] = part["calendar_weeks"]
        catalog.setdefault("calendar_weeks", {}).update(part["calendar_weeks"])


class UnsupportedSchedule(ValueError):
    pass


def parse_schedule(filepath, raw=None):
    raw = raw if raw is not None else Path(filepath).read_bytes()
    catalog = {}
    for sheet in collect_sheets(raw):
        if sheet.ncols < 7 or sheet.nrows < 14:
            continue
        try:
            part = parse_sheet(sheet)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        if part and part["calendar_weeks"]:
            merge_catalog(catalog, part)
            for name, groups in part.get("mentions", {}).items():
                catalog.setdefault("mentions", {}).setdefault(name, set()).update(groups)
            header = " ".join(
                cell_text(sheet, r, c) for r in range(min(9, sheet.nrows)) for c in range(sheet.ncols)
            )
            faculty = re.search(r"\b(ФТКМ|ФАТ|ФЭВТ|ФТПП|ФЭУ|ХТФ|ФАСТИВ|ВКФ|ММФ|ФПИК)\b", header.upper())
            for group in part["groups"]:
                if faculty:
                    catalog.setdefault("faculty", {})[group] = faculty[1]
                elif "ВЕЧЕРНЕГО ТЕХНОЛОГИЧЕСКОГО ФАКУЛЬТЕТА" in header.upper():
                    catalog.setdefault("faculty", {})[group] = "ВТФ"
                course = re.search(r"[-– ]\s*([1-6])", group)
                if course:
                    catalog.setdefault("course", {})[group] = course[1]
    if not catalog.get("groups"):
        raise UnsupportedSchedule("Нет поддерживаемых листов расписания")
    return catalog


def is_hall(value):
    return bool(re.search(r"\bзал(?:а|ы|е)?\b", value, re.I))


def teacher_names(item):
    seen = set()
    for value in item["meta"]:
        if is_hall(value):
            continue
        value = re.sub(r"(?<=[а-яё])-(?=[а-яё])", "", value)
        value = re.sub(r"([А-ЯЁ][а-яё]+) ([а-яё]+)(?=\s+[А-ЯЁ]\.)", r"\1\2", value)
        value = re.sub(r"(?<=\.)\s+(?=(?:доц|проф|асс)\.)", ", ", value)
        value = re.sub(r"([А-ЯЁ]),(?=[А-ЯЁ]\.)", r"\1.", value)
        for part in re.split(r"[,;/&]|\s+и\s+", value):
            part = re.sub(
                r"^(?:(?:ст|доц|проф|преподаватель|преп|пр|ассистент|ассист|асс|акад|асп)(?:\.\s*|\s+))+",
                "",
                part.strip(),
                flags=re.I,
            )
            part = re.sub(r"\s+(?:[А-ЯЁ]\s*[-–]?\s*)?\d+.*$|\s*\((?:англ|нем|фр)\.?\)$", "", part)
            m = re.fullmatch(
                r"([А-ЯЁ][а-яё]{2,}(?:-[А-ЯЁа-яё][а-яё]+)?)(?:[\s.]*([А-ЯЁ])(?:[\s.]*([А-ЯЁ]))?\.?)?",
                part.strip(),
            )
            if not m or m[1].casefold() in {
                "английский",
                "немецкий",
                "французский",
                "вакансия",
                "руководитель",
                "испанский",
                "китайский",
                "итальянский",
                "зал",
                "лекция",
                "практика",
                "семинар",
                "лабораторная",
                "физкультура",
                "англ",
                "нем",
                "фитнес",
                "спортзал",
                "вак",
                "каф",
                "ауд",
                "руковод",
                "начальник",
            }:
                continue
            name = m[1] + (" " + "".join(i + "." for i in m.groups()[1:] if i) if m[2] else "")
            if name not in seen:
                seen.add(name)
                yield name


def teacher_exams(parsed, files):
    teachers = dict(parsed.setdefault("class_teachers", parsed["teachers"]))
    exams = {}
    for groups in files.values():
        for group, events in groups.items():
            for date, clock, title, staff, room in events:
                for name in teacher_names({"meta": [staff]}):
                    teachers.setdefault(name, set())
                    exams.setdefault(name, {}).setdefault((date, clock, title, room), set()).add(group)
    parsed.update(teachers=teachers, teacher_exams=exams)


def build_index(parsed):
    teachers = {}
    for group, weeks in parsed["data"].items():
        for week in weeks.values():
            for lessons in week.values():
                for lesson in lessons:
                    for name in teacher_names(lesson):
                        teachers.setdefault(name, set()).add(group)
    for name in parsed.get("mentions", {}):
        teachers.setdefault(name, set())
    parsed["teachers"] = teachers


def seed_schedules(folder):
    archive = folder.with_suffix(".zip")
    if not archive.is_file():
        return
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive) as source:
        for name in source.namelist():
            if not re.fullmatch(r"[a-f0-9]{64}\.xlsx?", name):
                continue
            dest = folder / name
            if not dest.exists():
                tmp = dest.with_suffix(".seed")
                tmp.write_bytes(source.read(name))
                os.replace(tmp, dest)


def read_catalog(filepath, folder):
    try:
        seed_schedules(folder)
    except (OSError, zipfile.BadZipFile) as exc:
        print(f"Не удалось прочитать schedules.zip: {exc}", flush=True)
    parsed = {}
    digest = hashlib.sha256()
    files = [Path(filepath)] + sorted(folder.glob("*.xls*"))
    skipped = 0
    for file in files:
        if file.name.startswith("~$") or file.suffix.lower() not in (".xls", ".xlsx"):
            continue
        try:
            raw = file.read_bytes()
            part = parse_schedule(file, raw)
        except Exception as exc:
            if file == Path(filepath):
                raise
            skipped += 1
            print(f"Пропущен файл {file.name}: {type(exc).__name__}", flush=True)
            continue
        for name, gs in part.get("mentions", {}).items():
            parsed.setdefault("mentions", {}).setdefault(name, set()).update(gs)
        digest.update(hashlib.sha256(raw).digest())
        for key in ("faculty", "course"):
            parsed.setdefault(key, {}).update(part.get(key, {}))
        for group in part["groups"]:
            merge_catalog(parsed, dict(part, groups=[group], calendar_weeks=part["calendars"][group]))
    parsed["groups"].sort(key=search_key)
    for field in ("faculty", "course"):
        parsed[field] = {g: parsed[field][g] for g in parsed["groups"] if g in parsed[field]}
    parsed["skipped"] = skipped
    build_index(parsed)
    return parsed, digest.hexdigest()


def sync_catalog(folder):
    folder.mkdir(exist_ok=True)
    found = set()
    errors = 0
    unsupported = 0
    with httpx.Client(timeout=8, follow_redirects=True, transport=httpx.HTTPTransport(retries=1)) as client:
        for dep in DEPARTMENTS:
            try:
                page = client.get(CATALOG + dep)
                page.raise_for_status()
                links = WorkbookLinks()
                links.feed(page.text)
                if not links.links:
                    errors += 1
                found.update(links.links)
            except httpx.HTTPError:
                errors += 1
        for url in sorted(found):
            dest = folder / (
                hashlib.sha256(url.encode()).hexdigest() + Path(urlparse(url).path).suffix.lower()
            )
            try:
                headers = (
                    {"If-Modified-Since": formatdate(dest.stat().st_mtime, usegmt=True)}
                    if dest.exists()
                    else {}
                )
                response = client.get(url, headers=headers)
                if response.status_code == 304:
                    continue
                response.raise_for_status()
                raw = response.content
                if dest.exists() and dest.read_bytes() == raw:
                    continue
                parse_schedule(dest, raw)
                tmp = dest.with_suffix(".part")
                tmp.write_bytes(raw)
                os.replace(tmp, dest)
            except UnsupportedSchedule:
                unsupported += 1
            except Exception as exc:
                errors += 1
                print(f"Ошибка загрузки {dest.name}: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
    if unsupported:
        print(f"Пропущено таблиц неподдерживаемого формата: {unsupported}", flush=True)
    return len(found), errors


async def refresh_catalog(context):
    folder = Path(EXCEL_FILE).with_name("schedules")
    found, errors = await asyncio.to_thread(sync_catalog, folder)
    context.bot_data["sync"] = f"Ссылок на таблицы: {found} · ошибок загрузки или разбора: {errors}"
    if found or folder.exists():
        await reload_catalog(context.bot_data)
        print(
            f"После обновления групп: {len(context.bot_data['parsed']['groups'])}. Ошибок: {errors}",
            flush=True,
        )


async def reload_catalog(info):
    async with catalog_lock:
        updated = await asyncio.to_thread(load_schedule_version, EXCEL_FILE, DATA / "schedule_history.json")
        teacher_exams(updated["parsed"], info.get("exams", {}))
        info.update(updated)


catalog_lock = asyncio.Lock()


def parse_sheet(sheet):
    day_col = next(
        (
            c
            for c in (4, 0, 6)
            if any(cell_text(sheet, r, c).upper() in DAYS_RU for r in range(min(25, sheet.nrows)))
        ),
        None,
    )
    if day_col is None:
        return
    pair_col = 7 if day_col == 6 else 5
    starts = [r for r in range(sheet.nrows) if cell_text(sheet, r, day_col).upper() in DAYS_RU]
    if not starts:
        return
    title = " ".join(cell_text(sheet, r, c) for r in range(min(starts[0], 10)) for c in range(sheet.ncols))
    years = re.search(r"(20\d\d)\s*[-–—/]\s*(?:20)?\d\d", title)
    if not years:
        return
    year = int(years[1])
    merges = {(r, c): end for r, _, c, end in sheet.merged_cells}
    month_start = {0: 1, 4: 0, 6: 2}[day_col]
    header = next(
        (r for r in range(starts[0] - 1, -1, -1) if "сент" in cell_text(sheet, r, month_start).lower()),
        starts[0] - 1,
    )
    groups = {}
    for c in range(pair_col + 1, sheet.ncols):
        name = cell_text(sheet, header, c)
        if re.search(r"[А-Яа-яA-Za-z]", name) and re.search(r"\d", name) and len(name.encode()) < 50:
            groups[name] = (c, merges.get((header, c), min(c + 4, sheet.ncols)))
    mentions = {}
    for group, (left, right) in groups.items():
        for r in range(starts[0], sheet.nrows):
            for col in range(left, right):
                raw = sheet.cell_value(r, col)
                if isinstance(raw, str) and "." in raw and re.search(r"[А-ЯЁ][а-яё]{2}", raw):
                    for name in teacher_names({"meta": [" ".join(raw.split())]}):
                        if "." in name:
                            mentions.setdefault(name, set()).add(group)
    data = {g: {} for g in groups}
    subjects = {g: [] for g in groups}
    calendar = {}
    week_num = 0
    for start in starts:
        day = cell_text(sheet, start, day_col).upper()
        if day == DAYS_RU[0]:
            week_num += 1
        week = f"неделя {week_num}"
        # Each day has one three-row band per pair.
        slots = []
        r = start
        while r < sheet.nrows and normalize_pair_key(cell_text(sheet, r, pair_col)) in PAIR_TIMES:
            if r != start and cell_text(sheet, r, day_col).upper() in DAYS_RU:
                break
            slots.append(r)
            r += 3
        for row in range(start, r):
            for month, column in MONTH_COL_MAP.items():
                value = sheet.cell_value(row, month_start + column)
                if isinstance(value, float) and value.is_integer() and 1 <= value <= 31:
                    if int(value) == 31 and month in (9, 11):
                        continue
                    calendar[(year, month, int(value))] = week
        for group, (left, right) in groups.items():
            lessons = []
            for i, row in enumerate(slots):
                for col in range(pair_col + 1, right):
                    end = merges.get((row, col), col + 1)
                    title = cell_text(sheet, row, col)
                    if end <= left or not subject_title(title):
                        continue
                    lessons.extend(
                        read_lesson(
                            sheet, row, col, end, slots, i, left, right, col < left or end > right, pair_col
                        )
                    )
                    if title not in subjects[group]:
                        subjects[group].append(title)
            data[group].setdefault(week, {})[day] = lessons
    subject_index = {}
    for group, raw_titles in subjects.items():
        index = {}
        for raw in raw_titles:
            title = SUBJECT_ALIASES.get(raw, raw)
            # Previously sent keyboards and pending note prompts use the raw title hash.
            index[subject_key(group, raw)] = title
            index[subject_key(group, title)] = title
        subjects[group] = list(dict.fromkeys(index.values()))
        subject_index[group] = index
    return dict(
        mentions=mentions,
        groups=list(groups),
        calendar_weeks=calendar,
        data=data,
        group_subjects=subjects,
        subject_index=subject_index,
    )


def resolve_week_key(parsed: dict, target_dt: datetime, group=None) -> str:
    calendar = parsed.get("calendars", {}).get(group, parsed["calendar_weeks"])
    return calendar.get((target_dt.year, target_dt.month, target_dt.day), "")


def get_active_lessons_for_date(parsed: dict, group: str, target_dt: datetime, subgroup=None) -> list[dict]:
    week = resolve_week_key(parsed, target_dt, group)
    lessons = parsed["data"].get(group, {}).get(week, {}).get(DAYS_RU[target_dt.weekday()], [])
    return sorted(
        (
            item
            for item in lessons
            if (not subgroup or item["subgroup"] in (None, subgroup))
            and (not item["dates"] or (target_dt.day, target_dt.month) in item["dates"])
        ),
        key=lambda item: item["first"],
    )


def format_pair_block(item):
    first, last = item["first"], item["last"]
    start = PAIR_TIMES[f"{first}-{first + 1}"].split("-")[0].replace(".", ":")
    end = PAIR_TIMES[f"{last - 1}-{last}"].split("-")[1].replace(".", ":")
    rooms, teachers = [], []
    for value in item["meta"]:
        if is_hall(value):
            rooms.append(value)
        elif re.search(r"\d", value):
            rooms.append("ауд. " + value)
        else:
            teachers.append(value)
    place = " · ".join(html.escape(room) for room in rooms)
    details = [item["kind"], *teachers]
    if item["subgroup"]:
        details.append(f"подгр. {item['subgroup']}")
    return (
        f"<b>{start} – {end}</b>"
        + (f"   ·   📍 {place}" if place else "")
        + f"\n<b>{html.escape(item['subject'])}</b>\n"
        + "<i>"
        + html.escape(" · ".join(details))
        + "</i>"
    )


def format_day_section_header(day_title, subtitle=None):
    header = f"🗓 <b>{html.escape(day_title.capitalize())}</b>"
    return header + ("\n" + html.escape(subtitle) if subtitle else "")


def format_day_text(parsed: dict, group: str, target_dt: datetime, label: str, subgroup=None) -> str:
    week_key = resolve_week_key(parsed, target_dt, group)
    pretty_date = format_ru_date_with_weekday(target_dt)

    lessons = get_active_lessons_for_date(parsed, group, target_dt, subgroup)
    header = format_day_section_header(pretty_date, "  ·  ".join(filter(None, (label, group, week_key))))
    if not week_key:
        return f"{header}\n\n<i>На эту дату в файле нет расписания.</i>"
    if not lessons:
        return f"{header}\n\n<i>Занятий нет</i>"

    cards = [format_pair_block(item) for item in lessons]
    return header + "\n\n" + "\n\n".join(cards)


def format_week_text(parsed: dict, group: str, target_dt: datetime, subgroup=None) -> str:
    monday_dt = target_dt - timedelta(days=target_dt.weekday())

    parts = [f"<b>{html.escape(group)} · Неделя с {monday_dt:%d.%m.%Y}</b>"]

    for day_offset in range(6):
        cur_dt = monday_dt + timedelta(days=day_offset)
        day_heading = format_ru_date_with_weekday(cur_dt)
        lessons = get_active_lessons_for_date(parsed, group, cur_dt, subgroup)

        parts.append("\n" + format_day_section_header(day_heading))
        if not resolve_week_key(parsed, cur_dt, group):
            parts.append("<i>На эту дату в файле нет расписания.</i>")
        elif not lessons:
            parts.append("<i>Занятий нет</i>")
        else:
            for item in lessons:
                parts.append(format_pair_block(item))

    return "\n".join(parts).strip()


EXAM_SITE = "https://www.vstu.ru/student/raspisaniya/exam/"
EXAM_CACHE = DATA / "exams.json"
EXAM_CODE = re.compile(r"[А-Яа-яЁёA-Za-z]{1,12}\s*[-–]\s*\d+(?:[./]\d+)?\s*[А-Яа-яЁёA-Za-z]*")


def exam_clock(value):
    if re.fullmatch(r"0\.\d{5,}", value):
        minutes = round(float(value) * 1440)
        return f"{minutes // 60:02}:{minutes % 60:02}"
    match = re.search(r"\b(\d{1,2})[:.](\d{2})\b", value)
    return f"{int(match[1]):02}:{match[2]}" if match else ""


def parse_exams(raw):
    invalid = []
    groups = {}
    for sheet in collect_sheets(raw):
        rows = [[cell_text(sheet, r, c) for c in range(sheet.ncols)] for r in range(sheet.nrows)]
        header = next(
            (
                r
                for r, row in enumerate(rows[:20])
                if any(EXAM_CODE.fullmatch(x.replace(" /", "/")) for x in row)
            ),
            None,
        )
        if header is None:
            continue
        columns = {}
        for c, value in enumerate(rows[header]):
            for name in value.replace(" /", "/").split(","):
                if EXAM_CODE.fullmatch(name.strip()):
                    name = re.sub(r"\s+", "", name).replace("–", "-")
                    if name.casefold() == "эув-18":  # truncated second label in the source
                        continue
                    columns.setdefault(c, []).append(name)
                    groups.setdefault(name, [])
        for top, bottom, left, right in sheet.merged_cells:
            for r in range(top, bottom):
                for c in range(left, right):
                    rows[r][c] = rows[top][left]

        def add(col, day, month, clock, title, teacher, room):
            # Winter session crosses New Year. Only load the matching semester.
            if not title or month not in (11, 12, 1, 2):
                return
            try:
                date = datetime(2026 if month >= 9 else 2027, month, day)
            except ValueError:
                invalid.append((day, month))
                return
            item = [date.date().isoformat(), clock, title, teacher, room]
            for name in columns[col]:
                if item not in groups[name]:
                    groups[name].append(item)

        if rows[header][0].lower() == "группы":
            # In FPIK sheets the day label is centred inside a bordered block.
            start = header + 1
            for end in range(start, len(rows)):
                border = sheet.book.xf_list[sheet.cell_xf_index(end, 0)].border
                if not border.bottom_line_style and end + 1 < len(rows):
                    continue
                block = range(start, end + 1)
                start = end + 1
                dates = [m for r in block if (m := re.match(r"(\d+) (дек|янв|фев)", rows[r][0], re.I))]
                if len(dates) != 1:
                    continue
                month = {"дек": 12, "янв": 1, "фев": 2}[dates[0][2].lower()]
                for r in block:
                    for c, x in enumerate(rows[r]):
                        m = re.match(r"(\d+:\d+)\s*экз(?:амен)?\.?\s*(.*)", x, re.I)
                        if not m or r + 1 >= len(rows):
                            continue
                        owner = next((k for k in columns if rows[header][k] == rows[header][c]), None)
                        title = next(
                            (
                                rows[j][c]
                                for j in (r - 1, r - 2)
                                if rows[j][c] and not rows[j][c][0].isdigit()
                            ),
                            "",
                        )
                        if owner is not None:
                            add(owner, int(dates[0][1]), month, m[1], title, rows[r + 1][c], m[2])
        elif rows[header + 1][1] == "1-2":
            for r in range(header + 1, len(rows) - 1):
                for c in columns:
                    if "(экз" not in rows[r][c].lower():
                        continue
                    pos = header + 3 + 16 * ((r - header - 1) // 16)
                    label = rows[pos][0] if pos < len(rows) else ""
                    if not label.isdecimal():
                        invalid.append((label[:12], 12))
                        continue
                    day = int(label)
                    title = rows[r][c].split("(экз")[0].strip()
                    clock = "Часы " + rows[r][1]
                    if r + 2 < len(rows) and rows[r + 2][c] == rows[r][c]:
                        clock = clock.split("-")[0] + "–" + rows[r + 2][1].split("-")[-1]
                    elif rows[r - 2][c] == rows[r][c]:
                        continue
                    add(c, day, 12, clock, title, rows[r + 1][c], rows[r + 1][c + 1])
        else:
            default = next(
                (exam_clock(x) for row in rows for x in row if re.match(r"начало экзаменов в \d", x, re.I)),
                "",
            )
            for r in range(header + 3, len(rows) - 2, 5):
                for c in columns:
                    m = re.fullmatch(r"(\d{1,2})(?:\.(\d{2}))?", rows[r][c])
                    if m:
                        add(
                            c,
                            int(m[1]),
                            int(m[2] or 1),
                            exam_clock(rows[r + 1][c]) or default,
                            rows[r - 2][c],
                            rows[r - 1][c],
                            rows[r + 2][c],
                        )
    if invalid:
        raise ValueError(f"Некорректная дата экзамена: {invalid[0]}")
    return groups


def read_exams():
    try:
        source = EXAM_CACHE if EXAM_CACHE.exists() else Path(__file__).with_name("exams.json")
        return json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sync_exams(old):
    from urllib.parse import unquote

    result = dict(old)
    seed = Path(__file__).with_name("exam_hashes.json")
    hashes = json.loads(seed.read_text(encoding="utf8")) if seed.exists() else {}
    hashes_path = DATA / "exam_hashes.json"
    if EXAM_CACHE.exists():
        hashes = json.loads(hashes_path.read_text(encoding="utf8")) if hashes_path.exists() else {}
    errors = 0
    checked = set()
    attempted = set()
    with httpx.Client(timeout=10, follow_redirects=True, transport=httpx.HTTPTransport(retries=1)) as client:
        for dep in ("all", "mag", "fpik", "asp", "vkf", "mmf"):
            try:
                page = client.get(EXAM_SITE + "index.php?dep=" + dep)
                page.raise_for_status()
                if not re.search(r"1й семестр 2026-2027", page.text):
                    continue
                links = WorkbookLinks()
                links.feed(page.text)
            except httpx.HTTPError:
                errors += 1
                continue
            for link in set(links.links):
                url = unquote(link)
                if url in attempted or "/upload/raspisanie/e/" not in url:
                    continue
                attempted.add(url)
                try:
                    response = client.get(url)
                    response.raise_for_status()
                    if not response.content.startswith((b"PK", b"\xd0\xcf")):
                        raise ValueError("Вместо таблицы получен другой формат")
                    digest = hashlib.sha256(response.content).hexdigest()
                    if url in old and hashes.get(url) == digest:
                        checked.add(url)
                        continue
                    groups = parse_exams(response.content)
                    if not groups:
                        raise ValueError("В таблице не распознаны группы")
                    checked.add(url)
                    if groups and (any(groups.values()) or not any(old.get(url, {}).values())):
                        result[url] = groups
                        hashes[url] = digest
                    else:
                        raise ValueError("Исчезли все экзамены из ранее заполненного файла")
                except Exception as exc:
                    errors += 1
                    print(
                        f"Экзамены · {url.split('/')[-1]} · {type(exc).__name__} · {str(exc)[:120]}",
                        flush=True,
                    )
    if result != old:
        tmp = EXAM_CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, EXAM_CACHE)
        tmp = hashes_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(hashes, ensure_ascii=False), encoding="utf8")
        os.replace(tmp, hashes_path)
    return result, len(checked), errors


async def refresh_exams(context):
    files, checked, errors = await asyncio.to_thread(sync_exams, context.bot_data.get("exams", {}))
    teacher_exams(context.bot_data["parsed"], files)
    context.bot_data.update(exams=files, exam_sync=f"Экзамены · проверено {checked}, ошибок {errors}")
    if not checked or errors:
        await alert(context, context.bot_data["exam_sync"])


def exam_screen(files, group, data):
    from urllib.parse import quote

    names = sorted({n for groups in files.values() for n in groups}, key=search_key)
    if data.startswith("exlist:"):
        page = int(data.split(":")[1])
        chunk = names[page * 18 : page * 18 + 18]
        buttons = [(n, "exam:" + n) for n in chunk]
        rows = [buttons[i : i + 3] for i in range(0, len(buttons), 3)]
        nav = []
        if page:
            nav.append(("‹", "exlist:" + str(page - 1)))
        if (page + 1) * 18 < len(names):
            nav.append(("›", "exlist:" + str(page + 1)))
        if nav:
            rows.append(nav)
        return f"<b>Экзамены · все группы</b>\nСтраница {page + 1} из {(len(names) + 17) // 18}", keyboard(
            *rows, [("Моя группа", "view:exams")]
        )
    if data.startswith("exam:"):
        group = data.split(":", 1)[1]
    lines = [f"🎓 <b>Экзамены  ·  {html.escape(group)}</b>", "Зимняя сессия 2026/27"]
    events, links = set(), []
    keys = {search_key(n.split("(")[0]) for n in group.split(",")}
    for url, groups in files.items():
        for name, items in groups.items():
            if search_key(name) in keys:
                events.update(tuple(x) for x in items)
                if not any(quote(url, safe=":/") in link for link in links):
                    links.append(
                        f'<a href="{quote(url, safe=":/")}">Таблица ВолгГТУ · {html.escape(name)}</a>'
                    )
    for date, clock, title, teacher, room in sorted(events):
        stamp = datetime.fromisoformat(date).strftime("%d.%m.%Y")
        lines.extend(
            ["", f"🗓 <b>{stamp} · {html.escape(clock or 'время уточняется')}</b>", html.escape(title)]
        )
        if teacher:
            lines.append(html.escape(teacher))
        if room:
            lines.append("📍 Ауд. " + html.escape(room))
    if any("втз463с" == k for k in keys):
        lines.append("\nПо микропроцессорам в файле указана дата вне текущей сессии. Уточни её на кафедре.")
    if not events:
        lines.append(
            "\nДля этой группы экзамены в загруженных таблицах не найдены. Проверь расписание на сайте."
        )
    lines.extend(["", *links, f'<a href="{EXAM_SITE}">Все расписания ВолгГТУ</a>'])
    rows = [[("Все группы", "exlist:0")]] if names else []
    if data.startswith("exam:"):
        rows.append([("Моя группа", "view:exams")])
    return "\n".join(lines), keyboard(*rows, [("‹ Расписание", "schedule"), ("⌂ Главная", "back_menu")])


def format_semwork_list_text(parsed: dict, group: str, rec: dict) -> str:
    subjects = parsed.get("group_subjects", {}).get(group, [])
    group_notes = (rec.get("sem_notes") or {}).get(group) or {}

    lines = [
        "📝 <b>Заметки по предметам</b>",
        f"<i>Группа: {html.escape(group)}</i>",
    ]
    if not subjects:
        lines.append("Предметы не найдены.")
    else:
        for subj in subjects:
            notes = group_notes.get(subj) or []
            if notes:
                lines.append(f"\n<b>{html.escape(subj)}</b>")
            for n_item in notes:
                lines.append(f"   — {html.escape(note_label(n_item))}")

    lines.append("\nВыбери предмет для заметок:")
    return "\n".join(lines)


def format_semwork_subject_text(group: str, subj: str, notes: list[str]) -> str:
    lines = [
        f"<b>{html.escape(subj)}</b>",
        f"<i>Группа: {html.escape(group)}</i>",
    ]
    if notes:
        for idx, n_txt in enumerate(notes, start=1):
            lines.append(f"{idx}. {html.escape(note_label(n_txt))}")
    else:
        lines.append("Заметок пока нет.")
    lines.append("\nНапиши текст заметки следующим сообщением:")
    return "\n".join(lines)


def format_support_text() -> str:
    return (
        "<b>Связь с админом</b>\n"
        "<i>По всем вопросам и предложениям можете обращаться ко мне</i>\n\n"
        f"Контакт: <b>@{html.escape(ADMIN_USERNAME)}</b>"
    )


def format_time_prompt_text(cur_t: str | None) -> str:
    t_label = cur_t or "выключена"
    return (
        "<b>Расписание дня · Волгоград</b>\n"
        f"Сейчас: <b>{html.escape(t_label)}</b>\n"
        "Напиши время в формате <b>ЧЧ:ММ</b> (например, <b>07:20</b>):"
    )


def group_picker(names, page=0, prefix="pick"):
    names = list(names)
    page = max(0, min(page, (len(names) - 1) // 12))
    choices = [(name, f"{prefix}:{subject_key('group', name)}") for name in names[page * 12 : page * 12 + 12]]
    rows = [choices[i : i + 2] for i in range(0, len(choices), 2)]
    rows.extend(page_navigation("directory", page, len(names), 12))
    rows.append(
        [
            ("Найти группу", "lookup:group" if prefix == "pick" else "lookup:gap"),
            ("Преподаватели", "lookup:teacher"),
        ]
    )
    rows.append([("В меню", "back_menu")])
    rows.append([("Оригиналы расписаний", "sources")])
    return keyboard(*rows)


def groups_keyboard(groups):
    return group_picker(groups)


def search_key(name):
    return re.sub(r"[\s.\-–—]", "", name.casefold().replace("ё", "е"))


def directory_results(parsed, rec, page=0):
    mode, term = rec.get("directory", ["group", ""])
    needle = search_key(term)
    source = parsed["teachers"] if mode == "teacher" else parsed["groups"]
    names = sorted(
        (name for name in source if needle in search_key(name)),
        key=lambda n: (not search_key(n).startswith(needle), n),
    )
    if mode == "gap":
        names = [name for name in names if name != rec.get("group")]
    if not names:
        return "Совпадений нет. Попробуй другую часть названия или фамилии.", keyboard(
            [("Оригиналы расписаний", "sources")], [("В меню", "back_menu")]
        )
    if mode != "teacher":
        return "Выбери группу.", group_picker(names, page, "gap" if mode == "gap" else "pick")
    rows = [
        [(name, "teacher:" + subject_key("teacher", name) + ":0")]
        for name in names[page * 10 : page * 10 + 10]
    ]
    rows.extend(page_navigation("directory", page, len(names), 10))
    rows.append([("Новый поиск", "lookup:teacher"), ("В меню", "back_menu")])
    return "Выбери преподавателя.", keyboard(*rows)


def teacher_week(parsed, name, now, offset):
    monday = now - timedelta(days=now.weekday()) + timedelta(weeks=offset)
    lines = [f"<b>{html.escape(name)}</b> · {monday:%d.%m}–{monday + timedelta(days=6):%d.%m.%Y}"]
    for i in range(7):
        day = monday + timedelta(days=i)
        cards = {}
        for group in sorted(parsed["teachers"][name]):
            for item in get_active_lessons_for_date(parsed, group, day):
                if name in teacher_names(item):
                    cards.setdefault((item["first"], format_pair_block(item)), []).append(group)
        if cards:
            lines.append("<b>" + format_ru_date_with_weekday(day).capitalize() + "</b>")
            for (_, card), groups in sorted(cards.items()):
                lines.append(card + "\n" + html.escape(", ".join(groups)))
    if not parsed["teachers"][name] and name in parsed.get("mentions", {}):
        lines.append(
            "Есть в таблицах групп "
            + html.escape(", ".join(sorted(parsed["mentions"][name])))
            + ". Даты пар проверь в оригинале."
        )
    elif len(lines) == 1 and parsed["teachers"][name]:
        lines.append("В загруженных таблицах занятий на этой неделе нет.")
    for (date, clock, title, room), groups in sorted(parsed.get("teacher_exams", {}).get(name, {}).items()):
        lines.append(
            "🎓 Экзамен · "
            + html.escape(
                " · ".join(
                    filter(
                        None,
                        [
                            datetime.fromisoformat(date).strftime("%d.%m.%Y"),
                            clock,
                            title,
                            room,
                            ", ".join(sorted(groups)),
                        ],
                    )
                )
            )
        )
    prefix = "teacher:" + subject_key("teacher", name)
    return "\n\n".join(lines), keyboard(
        [("← Неделя", f"{prefix}:{offset - 1}"), ("Неделя →", f"{prefix}:{offset + 1}")],
        [("Другой преподаватель", "lookup:teacher"), ("В меню", "back_menu")],
    )


def shared_breaks(parsed, rec, other, now):
    group = rec["group"]
    lines = [f"<b>Общие окна · {html.escape(group)} и {html.escape(other)}</b>"]
    for i in range(14):
        day = now + timedelta(days=i)
        spans = []
        for name, sg in [(group, rec.get("subgroup")), (other, None)]:
            spans.append(
                sorted(
                    lesson_bounds(day, item) for item in get_active_lessons_for_date(parsed, name, day, sg)
                )
            )
        if not all(spans):
            continue
        cursor = max(now, spans[0][0][0], spans[1][0][0])
        limit = min(max(end for _, end in times) for times in spans)
        for start, end in sorted(spans[0] + spans[1]):
            stop = min(start, limit)
            if stop - cursor >= timedelta(minutes=30):
                lines.append(f"{day:%d.%m} · {cursor:%H:%M}–{stop:%H:%M}")
            cursor = max(cursor, end)
            if cursor >= limit:
                break
    if len(lines) == 1:
        lines.append("На ближайшие 14 дней общих окон от 30 минут между парами не найдено.")
    return "\n".join(lines)


def time_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(text="Выключить расписание дня", callback_data="set_time:off"),
                InlineKeyboardButton(text="Назад", callback_data="alerts"),
            ]
        ]
    )


def back_only_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(text="Назад в меню", callback_data="back_menu")]])


def support_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    text=f"Написать @{ADMIN_USERNAME}",
                    url=f"https://t.me/{ADMIN_USERNAME}",
                )
            ],
            [InlineKeyboardButton(text="Назад в меню", callback_data="back_menu")],
        ]
    )


def semwork_subjects_keyboard(parsed: dict, group: str) -> InlineKeyboardMarkup:
    subjects = parsed["group_subjects"].get(group, [])
    rows: list[list[InlineKeyboardButton]] = []
    for subj_name in subjects:
        h_key = subject_key(group, subj_name)
        short_label = subj_name if len(subj_name) <= 34 else subj_name[:31] + "..."
        rows.append([InlineKeyboardButton(text=short_label, callback_data=f"sem_subj:{h_key}")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="works")])
    return InlineKeyboardMarkup(rows)


def semwork_subject_keyboard(h_key: str, has_notes: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    rows.append([InlineKeyboardButton("Добавить с дедлайном", callback_data=f"dated_note:{h_key}")])
    if has_notes:
        rows.append([InlineKeyboardButton(text="Очистить заметки", callback_data=f"sem_clear:{h_key}")])
    rows.append(
        [
            InlineKeyboardButton(text="К предметам", callback_data="menu_semwork"),
            InlineKeyboardButton(text="В меню", callback_data="back_menu"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def keyboard(*rows):
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(label, callback_data=action) for label, action in row] for row in rows]
    )


def main_menu_keyboard():
    return keyboard(
        [("Сегодня", "view:today"), ("Завтра", "view:tomorrow"), ("Неделя", "view:week")],
        [("📅 Расписание", "schedule"), ("🎓 Экзамены", "view:exams")],
        [("📝 Мои работы", "works"), ("🔔 Уведомления", "alerts")],
        [("🔎 Преподаватели", "lookup:teacher"), ("⚙️ Настройки", "settings")],
    )


def with_mini(markup):
    button = InlineKeyboardButton("Открыть Mini App  ↗", web_app=WebAppInfo(mini.URL))
    return InlineKeyboardMarkup([[button], *markup.inline_keyboard])


def day_keys(offset):
    return keyboard(
        [("‹ День", f"day:{offset - 1}"), ("Сегодня", "view:today"), ("День ›", f"day:{offset + 1}")],
        [("Вся неделя", "view:week"), ("⌂ Главная", "back_menu")],
    )


def back_to(section):
    return keyboard([("Назад", section)])


def home_screen(parsed, rec, now):
    group = rec.get("group")
    if group not in parsed["groups"]:
        rec.pop("directory", None)
        return "Выбери группу или нажми «Найти группу» и введи её номер.", groups_keyboard(parsed["groups"])
    subgroup = rec.get("subgroup")
    header = f"🎓 <b>ВолгГТУ  ·  {html.escape(group)}</b>" + (f"  ·  {subgroup} подгр." if subgroup else "")
    header += "\n" + format_ru_date_with_weekday(now).capitalize()
    lessons = get_active_lessons_for_date(parsed, group, now, subgroup)
    current = []
    upcoming = []
    for item in lessons:
        start, end = lesson_bounds(now, item)
        if start <= now < end:
            current.append((end, item))
        elif start > now:
            upcoming.append((start, item))
    if current:
        parts = [
            f"🟢 <b>Идёт пара</b>  ·  ещё {max(1, int((end - now).total_seconds() + 59) // 60)} мин\n\n{format_pair_block(item)}"
            for end, item in current
        ]
    elif upcoming:
        start = upcoming[0][0]
        minutes = (int((start - now).total_seconds()) + 59) // 60
        prior = [item["last"] for item in lessons if lesson_bounds(now, item)[1] <= now]
        gap = prior and upcoming[0][1]["first"] > max(prior) + 1
        label = f"Окно до {start:%H:%M}" if gap else f"Следующая пара · через {minutes} мин"
        parts = ["🕒 <b>" + label + "</b>\n"] + [
            format_pair_block(item) for when, item in upcoming if when == start
        ]
    else:
        parts = [
            "На сегодня всё."
            if lessons
            else "Сегодня занятий нет."
            if resolve_week_key(parsed, now, group)
            else "На сегодня в файле нет расписания."
        ]
        for y, m, d in sorted(parsed["calendar_weeks"]):
            day = datetime(y, m, d, tzinfo=TZ)
            if day.date() <= now.date():
                continue
            future = get_active_lessons_for_date(parsed, group, day, subgroup)
            if future:
                parts.append(f"\n🗓 <b>Следующая пара  ·  {day:%d.%m}</b>")
                parts.extend(
                    format_pair_block(item) for item in future if item["first"] == future[0]["first"]
                )
                break
    if current and upcoming:
        parts.append(f"\nДалее в {upcoming[0][0]:%H:%M}  ·  {html.escape(upcoming[0][1]['subject'])}")
    tasks = open_tasks(rec)
    if tasks:
        parts.append(f"\n📝 {datetime.fromisoformat(tasks[0][0]):%d.%m}  ·  {html.escape(tasks[0][1])}")
    return header + "\n\n" + "\n".join(parts), main_menu_keyboard()


def section_screen(section, parsed, rec, now):
    group = rec.get("group")
    if section == "back_menu" or group not in parsed["groups"]:
        return home_screen(parsed, rec, now)
    if section == "schedule":
        return "📅 <b>Расписание</b>  ·  " + html.escape(group), keyboard(
            [("Вся неделя", "view:week")],
            [("До конца дня", "remaining"), ("Следующая пара", "view:next")],
            [("Поиск по предмету", "search"), ("Изменения", "changes:0")],
            [("Преподаватели", "lookup:teacher"), ("Общее окно", "lookup:gap")],
            [("Экзамены", "view:exams"), ("Оригиналы", "sources")],
            [("⌂ Главная", "back_menu")],
        )
    if section == "settings":
        subgroup = rec.get("subgroup") or "обе"
        return "⚙️ <b>Настройки</b>\nВыбери группу, подгруппу или время уведомлений.", keyboard(
            [(f"Группа · {group}", "change_group"), (f"Подгруппа · {subgroup}", "subgroups")],
            [("Уведомления", "alerts"), ("Связь с админом", "menu_support")],
            [("⌂ Главная", "back_menu")],
        )
    tasks = open_tasks(rec)
    lines = ["📝 <b>Мои работы</b>  ·  " + html.escape(group)]
    rows = []
    if tasks:
        due, subject, ident, body = tasks[0]
        day = datetime.fromisoformat(due)
        label = "Просрочено" if day.date() < now.date() else "Ближайший дедлайн"
        lines.extend([f"{label} · {day:%d.%m.%Y}", f"<b>{html.escape(subject)}</b>", html.escape(body)])
        rows.append([("Отметить сданным", "finish:" + ident)])
    else:
        lines.append("Открытых дедлайнов нет.")
    rows.extend(
        [
            [("Все дедлайны", "tasks:0"), ("Заметки по предметам", "menu_semwork")],
            [("⌂ Главная", "back_menu")],
        ]
    )
    return "\n".join(lines), keyboard(*rows)


def alert_settings(rec):
    daily = rec.get("send_time") or "выкл."
    lead = rec.get("lead_minutes", 0)
    before = f"за {lead} мин" if lead else "выкл."
    deadlines = rec.get("deadline_time") or "выкл."
    return (
        "🔔 <b>Уведомления</b>\nВремя по Волгограду. Каждый тип можно отключить отдельно.",
        keyboard(
            [(f"Расписание дня · {daily}", "menu_time")],
            [(f"Перед парой · {before}", "lead_menu")],
            [(f"За день до дедлайна · {deadlines}", "deadline_menu")],
            [
                (
                    (
                        "Изменения расписания · вкл."
                        if rec.get("change_alerts")
                        else "Изменения расписания · выкл."
                    ),
                    "updates:off" if rec.get("change_alerts") else "updates:on",
                )
            ],
            [("Назад", "settings")],
        ),
    )


def remaining_today(parsed, group, now, subgroup):
    if not resolve_week_key(parsed, now, group):
        return "На сегодня в файле нет расписания."
    rows = []
    latest_end = None
    latest_hour = 0
    for item in get_active_lessons_for_date(parsed, group, now, subgroup):
        start, end = lesson_bounds(now, item)
        if end <= now:
            latest_end = max(latest_end or end, end)
            latest_hour = max(latest_hour, item["last"])
            continue
        if latest_end and item["first"] > latest_hour + 1 and start > max(latest_end, now):
            rows.append(f"<i>Окно · {max(latest_end, now):%H:%M}–{start:%H:%M}</i>")
        card = format_pair_block(item)
        rows.append(("Сейчас\n" if start <= now else "") + card)
        latest_end = max(latest_end or end, end)
        latest_hour = max(latest_hour, item["last"])
    if not rows:
        return "На сегодня пар больше нет."
    return (
        f"<b>До конца дня · {now:%d.%m}</b>\n\n"
        + "\n\n".join(rows)
        + f"\n\nКонец занятий в <b>{latest_end:%H:%M}</b>."
    )


def subject_search(parsed, group, subgroup, query, now):
    words = query.casefold().replace("ё", "е").split()
    matches = []
    for y, m, d in sorted(parsed["calendar_weeks"]):
        day = datetime(y, m, d, tzinfo=TZ)
        if day.date() < now.date():
            continue
        for item in get_active_lessons_for_date(parsed, group, day, subgroup):
            title = item["subject"]
            normalized = (title + " " + SUBJECT_ALIASES.get(title, title)).casefold().replace("ё", "е")
            if all(w in normalized for w in words) and lesson_bounds(day, item)[1] > now:
                matches.append(
                    f"<b>{day:%d.%m} · {DAYS_RU[day.weekday()].lower()}</b>\n" + format_pair_block(item)
                )
                if len(matches) == 10:
                    break
        if len(matches) == 10:
            break
    if not matches:
        return "Предстоящих пар по этому запросу нет. Попробуй часть названия предмета."
    return "<b>Поиск по предмету · ближайшие занятия (до 10)</b>\n\n" + "\n\n".join(matches)


def open_tasks(rec):
    return sorted(
        (n["due"], subject, n["id"], n["text"])
        for subject, notes in rec.get("sem_notes", {}).get(rec["group"], {}).items()
        for n in notes
        if isinstance(n, dict) and n.get("due") and not n.get("done")
    )


def personal_deadlines(rec, page):
    tasks = open_tasks(rec)
    size = 6
    page = max(0, min(page, (len(tasks) - 1) // size))
    lines = ["<b>Мои дедлайны</b> · " + html.escape(rec["group"])]
    rows = []
    for index, (due, subject, ident, body) in enumerate(
        tasks[page * size : (page + 1) * size], page * size + 1
    ):
        day = datetime.fromisoformat(due)
        lines.append(f"<b>{index}. {day:%d.%m.%Y} · {html.escape(subject)}</b>\n{html.escape(body[:400])}")
        rows.append([(f"Отметить сданным · №{index}", f"done:{ident}:{page}")])
    if not tasks:
        lines.append("Открытых дедлайнов нет. Добавить работу можно в разделе «Семестровые работы».")
    rows.extend(page_navigation("tasks", page, len(tasks), size))
    rows.append([("К предметам", "menu_semwork"), ("Назад", "works")])
    return "\n\n".join(lines), keyboard(*rows)


def page_navigation(prefix, page, total, size):
    buttons = []
    if page:
        buttons.append(("← Назад", f"{prefix}:{page - 1}"))
    if (page + 1) * size < total:
        buttons.append(("Дальше →", f"{prefix}:{page + 1}"))
    return [buttons] if buttons else []


def schedule_snapshot(parsed):
    result = {}
    for group in parsed["groups"]:
        slots = {}
        for y, m, d in parsed["calendar_weeks"]:
            day = datetime(y, m, d, tzinfo=TZ)
            for item in get_active_lessons_for_date(parsed, group, day):
                key = f"{day:%Y-%m-%d}/{item['first']:02d}-{item['last']:02d}"
                slots.setdefault(key, []).append(
                    [item["subgroup"], item["subject"], item["kind"], item["meta"]]
                )
        result[group] = slots
    return result


def load_revision(parsed, digest, path):
    old = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    if old.get("digest") == digest:
        return old
    current = schedule_snapshot(parsed)
    delta = {}
    previous = old.get("slots", {})
    if old:
        for group in previous.keys() | current.keys():
            before, after = previous.get(group, {}), current.get(group, {})
            for key in sorted(before.keys() | after.keys()):
                a, b = before.get(key, []), after.get(key, [])
                if a != b:
                    delta.setdefault(group, {})[key] = [a, b]
    revision = dict(digest=digest, id=uuid4().hex, slots=current, delta=delta, baseline=not old)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(revision, ensure_ascii=False), encoding="utf8")
    os.replace(tmp, path)
    return revision


def load_schedule_version(filepath, snapshot_path):
    file = Path(filepath)
    stat = file.stat()
    parsed, digest = read_catalog(file, file.with_name("schedules"))
    if not parsed["groups"] or not parsed["calendar_weeks"] or not any(parsed["group_subjects"].values()):
        raise ValueError("В Excel нет групп, дат или занятий")
    parsed["revision"] = load_revision(parsed, digest, snapshot_path)
    return dict(
        parsed=parsed,
        excel_signature=(stat.st_mtime_ns, stat.st_size),
        loaded=datetime.now(TZ),
        excel_modified=datetime.fromtimestamp(stat.st_mtime, TZ),
    )


def visible_changes(revision, group, subgroup, now):
    for key, (before, after) in revision.get("delta", {}).get(group, {}).items():
        day, hours = key.split("/")
        if day < now.date().isoformat():
            continue

        def visible(rows):
            return sorted(
                " · ".join([subject, kind, *meta] + ([f"подгр. {sg}"] if sg else []))
                for sg, subject, kind, meta in rows
                if not subgroup or sg in (None, subgroup)
            )

        a, b = visible(before), visible(after)
        if a == b:
            continue
        common = [v for v in a if v in b]
        for value in common:
            if value in b:
                a.remove(value)
                b.remove(value)
        dt = datetime.fromisoformat(day)
        first, last = map(int, hours.split("-"))
        lines = [f"<b>{dt:%d.%m.%Y} · {first}–{last} часы</b>"]
        lines.extend("Было: " + html.escape(v) for v in a)
        lines.extend("Стало: " + html.escape(v) for v in b)
        yield "\n".join(lines)


def changed_schedule(parsed, rec, now, page):
    revision = parsed.get("revision", {})
    changes = list(visible_changes(revision, rec["group"], rec.get("subgroup"), now))
    size = 6
    page = max(0, min(page, (len(changes) - 1) // size))
    lines = ["<b>Изменения расписания</b> · " + html.escape(rec["group"])]
    lines.extend(changes[page * size : (page + 1) * size])
    if not changes:
        lines.append(
            "Первая версия сохранена для сравнения."
            if revision.get("baseline")
            else "В последнем обновлении для тебя нет изменений на сегодня и будущие даты."
        )
    rows = page_navigation("changes", page, len(changes), size)
    rows.append([("Назад", "schedule")])
    return "\n\n".join(lines), keyboard(*rows)


def read_date(value, year):
    if re.fullmatch(r"\d{1,2}\.\d{1,2}", value):
        value += f".{year}"
    try:
        return datetime.strptime(value, "%d.%m.%Y").replace(tzinfo=TZ)
    except ValueError:
        return None


def lesson_bounds(day, item):
    first, last = item["first"], item["last"]
    start = PAIR_TIMES[f"{first}-{first + 1}"].split("-")[0]
    end = PAIR_TIMES[f"{last - 1}-{last}"].split("-")[1]
    return tuple(datetime.combine(day.date(), parse_time_str(t), TZ) for t in (start, end))


def next_lesson_text(parsed, group, now, subgroup):
    current, upcoming = [], []
    for year, month, day in sorted(parsed["calendar_weeks"]):
        date = datetime(year, month, day, tzinfo=TZ)
        if date.date() < now.date():
            continue
        first_start = None
        for item in get_active_lessons_for_date(parsed, group, date, subgroup):
            start, end = lesson_bounds(date, item)
            if start <= now < end:
                current.append(format_pair_block(item))
            elif start > now:
                if first_start is None:
                    first_start = start
                if start == first_start:
                    upcoming.append(format_pair_block(item))
        if upcoming:
            break
    parts = []
    if current:
        parts.append("<b>Сейчас идёт</b>\n" + "\n".join(current))
    if upcoming:
        parts.append(f"<b>Следующая пара · {date:%d.%m}</b>\n" + "\n".join(upcoming))
    else:
        parts.append("В загруженном расписании больше нет предстоящих пар.")
    return "\n\n".join(parts)


def note_label(note):
    if isinstance(note, dict):
        due = datetime.fromisoformat(note["due"]).strftime("%d.%m.%Y")
        return f"{note['text']} · до {due}" + (" · ✓ сдано" if note.get("done") else " · Не сдано")
    return str(note)


def owner_id():
    value = os.getenv("ADMIN_USER_ID", "").strip()
    return value if re.fullmatch(r"[1-9][0-9]{0,15}", value) else None


def private_owner(update):
    return str(update.effective_user.id) == owner_id() and update.effective_chat.type == "private"


async def myid_cmd(update, context):
    if update.effective_chat.type == "private":
        await update.effective_message.reply_text(f"Твой Telegram ID: {update.effective_user.id}")


def audience(users, parsed, target):
    mode, _, value = target.partition("=")
    ids = []
    for uid, rec in users.items():
        group = rec.get("group", "")
        if (
            not uid.isdecimal()
            or str(rec.get("chat_id")) != uid
            or rec.get("blocked")
            or rec.get("unreachable")
        ):
            continue
        if (
            mode == "all"
            or (mode == "group" and search_key(group or "") == search_key(value))
            or (
                mode in ("faculty", "course")
                and value.casefold() == str(parsed.get(mode, {}).get(group, "")).casefold()
            )
        ):
            ids.append(int(uid))
    return sorted(ids)


def cast_markup(state):
    if state.get("link"):
        return InlineKeyboardMarkup([[InlineKeyboardButton(state["label"], url=state["link"])]])


async def deliver(bot, uid, state):
    opts = dict(chat_id=uid, parse_mode="HTML", reply_markup=cast_markup(state))
    if state.get("photo"):
        return await bot.send_photo(photo=state["photo"], caption=state["text"], **opts)
    return await bot.send_message(text=state["text"], **opts)


async def broadcast_cmd(update, context):
    msg = update.effective_message
    if not private_owner(update):
        return
    old = await db(store.get, "cast")
    if old.get("status") in ("sending", "deleting"):
        return await msg.reply_text("Сначала дождись завершения предыдущей операции.")
    lines = (msg.text or msg.caption or "").splitlines()
    body = lines[0].partition(" ")[2].strip()
    target = "all"
    if "=" in body and re.match(r"^\w+\s*=", body) and not body.startswith(("group=", "faculty=", "course=")):
        return await msg.reply_text("Неизвестный фильтр. Проверь адресата через /admin.")
    if body.startswith(("@", "group=", "faculty=", "course=")):
        target = body
        body = ""
    if target != "all" and not re.fullmatch(r"(group|faculty|course)=.+", target):
        return await msg.reply_text("Укажи group=М-333, faculty=ФТКМ или course=3.")
    rest = lines[1:]
    opts = {}
    if rest and rest[-1].startswith("button="):
        label, _, link = rest.pop()[7:].partition("|")
        if (
            not 1 <= len(label) <= 40
            or not re.fullmatch(r"https://[^\s]+", link)
            or not urlparse(link).hostname
        ):
            return await msg.reply_text("Формат кнопки — button=Подробнее|https://www.vstu.ru/")
        opts.update(label=label, link=link)
    if msg.photo:
        opts["photo"] = msg.photo[-1].file_id
    body = "\n".join([body, *rest]).strip()
    if not body or len(body.encode("utf-16-le")) // 2 > (990 if msg.photo else 4000):
        return await msg.reply_text("Добавь текст до 4000 символов или до 990 для фото. Пример в /admin.")
    ids = audience(await db(store.users), context.bot_data["parsed"], target)
    if not ids:
        return await msg.reply_text("Нет получателей. Проверь группу, курс или факультет.")
    ident = uuid4().hex
    state = dict(
        status="draft",
        id=ident,
        owner=update.effective_user.id,
        ids=ids,
        target=target,
        text=f"<b>📢 Объявление</b>\n\n<blockquote>{html.escape(body)}</blockquote>",
        expires_at=epoch() + 900,
        **opts,
    )
    await deliver(context.bot, update.effective_user.id, state)
    await db(store.put, "cast", state)
    await msg.reply_text(
        f"Предпросмотр · {target if target != 'all' else 'Все'} · {len(ids)} получателей\nПодтверди в течение 15 минут.",
        reply_markup=keyboard([("Отправить", "cast:send:" + ident), ("Отмена", "cast:cancel:" + ident)]),
    )


async def broadcast_button(update, context):
    query = update.callback_query
    if not private_owner(update):
        return await query.answer("Только для владельца.")
    state = await db(store.get, "cast")
    _, action, ident = query.data.split(":")
    if (
        state.get("owner") != update.effective_user.id
        or state.get("status") != "draft"
        or ident != state["id"]
        or epoch() >= state["expires_at"]
    ):
        return await query.answer("Предпросмотр закрыт или устарел.")
    await query.answer()
    if action == "send":
        await db(store.start, state)
    else:
        await db(store.put, "cast", {})
    await db(store.log, f"{action} · {state['target']} · {ident[:8]}")
    await query.edit_message_text("Начал отправку." if action == "send" else "Отменено.")


async def broadcast_tick(context):
    state = await db(store.get, "cast")
    if state.get("status") not in ("sending", "deleting") or str(state.get("owner")) != owner_id():
        return
    if state.get("resume_at", 0) > epoch():
        return
    ident = state["id"]
    deleting = state["status"] == "deleting"
    source = "sent" if deleting else "queued"
    batch = await db(store.pending, ident, source)
    if not batch:
        counts = await db(store.counts, ident)
        state.update(status="done", counts=counts)
        await db(store.put, "last", state)
        await db(store.put, "cast", {})
        await db(store.log, "Завершено · " + ident[:8])
        await context.bot.send_message(chat_id=state["owner"], text=delivery_report(counts))
        return
    for uid, mid in batch:
        if not await db(store.transition, ident, uid, source, "unknown"):
            continue
        result = "unknown"
        try:
            if deleting:
                await context.bot.delete_message(chat_id=int(uid), message_id=mid)
                result = "deleted"
            else:
                async with user_lock(uid):
                    rec = (await db(store.users, uid)).get(uid, {})
                    if rec.get("blocked") or rec.get("unreachable") or str(rec.get("chat_id")) != uid:
                        result = "skipped"
                    else:
                        msg = await deliver(context.bot, int(uid), state)
                        result, mid = "sent", msg.message_id
        except RetryAfter as exc:
            await db(store.transition, ident, uid, "unknown", source)
            state["resume_at"] = epoch() + retry_seconds(exc)
            await db(store.put, "cast", state)
            return
        except Forbidden:
            result = "forbidden"
            if not deleting:
                async with user_lock(uid):
                    users = await db(store.users, uid)
                    if uid in users:
                        users[uid]["unreachable"] = True
                        await db(store.save, users)
        except BadRequest:
            result = "failed"
        except NetworkError:
            # Telegram may already have accepted the send. Avoid a duplicate on restart.
            pass
        await db(store.transition, ident, uid, "unknown", result, mid)
        await asyncio.sleep(0.065)


def delivery_report(counts):
    labels = {
        "queued": "В очереди",
        "sent": "Доставлено",
        "forbidden": "Нет доступа",
        "failed": "Ошибки",
        "unknown": "Без подтверждения",
        "deleted": "Удалено",
        "skipped": "Пропущено",
    }
    return "📢 Рассылка\n" + "\n".join(f"{labels.get(k, k)} · {v}" for k, v in sorted(counts.items()))


def admin_stats(users):
    now = datetime.now(TZ)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    active = [r for r in users.values() if r.get("last_seen", 0) >= midnight]
    daily = Counter(datetime.fromtimestamp(r["joined"], TZ).date() for r in users.values() if r.get("joined"))
    days = [now.date() - timedelta(days=i) for i in reversed(range(7))]
    peak = max(1, max(daily[d] for d in days))
    graph = "\n".join(f"{d:%d.%m}  {'▰' * round(10 * daily[d] / peak)} {daily[d]}" for d in days)
    return (
        f"👑 Администратор · {store.backend}\n\nПользователей · {len(users)}\n"
        f"Сегодня активны · {len(active)}\nГрупп сегодня · {len({u['group'] for u in active if u.get('group')})}\n"
        f"Заблокированы админом · {sum(bool(r.get('blocked')) for r in users.values())}\n"
        f"Недоступны для бота · {sum(bool(r.get('unreachable')) for r in users.values())}\n\n"
        "Новые за 7 дней · с момента обновления\n" + graph
    )


async def admin(update, context):
    query = update.callback_query
    if not private_owner(update):
        if query:
            return await query.answer("Только для владельца.")
        return await update.effective_message.reply_text("Доступ только владельцу в личном чате.")
    action = query.data[4:] if query else "home"
    if query:
        await query.answer()
    if action != "log":
        await db(store.log, action)
    rows = [[("‹ Панель", "adm:home")]]
    if action == "home":
        text = admin_stats(await db(store.users))
        rows = [
            [("👥 Пользователи", "adminusers:0"), ("🎓 Группы", "adm:groups:0")],
            [("📢 Рассылка", "adm:help"), ("📊 Доставка", "adm:delivery")],
            [("🛡 Защита", "adm:security"), ("📋 Журнал", "adm:log")],
            [("💾 Создать копию", "adm:backup"), ("⚙️ Состояние", "adm:health")],
        ]
    elif action == "help":
        text = (
            "📢 Объявления\n\n/broadcast Текст для всех\n\n/broadcast group=М-333\nТекст для группы\n"
            "button=Сайт|https://www.vstu.ru/\n\nВместо group можно указать faculty=ФТКМ или course=3. "
            "Адресат указывается на первой строке. Кнопка необязательна. Для фото используй команду в подписи. "
            "Перед отправкой проверь предпросмотр."
        )
    elif action == "security":
        text = (
            "🛡 Доступ по Telegram ID владельца. Защита от частых нажатий включена.\n"
            "/block 123456 — запретить доступ\n/unblock 123456 — вернуть доступ\n"
            "ID можно посмотреть в списке пользователей. Данные не удаляются."
        )
    elif action == "backup":
        count = await make_backup(context)
        text = f"Сохранено профилей · {count}. Копия в data/backups."
    elif action == "health":
        info = context.bot_data
        text = (
            f"База · {store.backend}\nГрупп · {len(info['parsed']['groups'])}\n"
            f"{info.get('sync', 'Загрузка расписания')}\n{info.get('exam_sync', 'Проверка экзаменов ожидается')}\n"
            f"Проверка рассылки · {info.get('last_dispatch', 'ожидается')}\nКопия · {info.get('backup', 'ожидается')}"
        )
    elif action == "log":
        text = "📋 Последние события\n" + "\n".join(
            f"{datetime.fromtimestamp(ts, TZ):%d.%m %H:%M}  {val}" for ts, val in await db(store.history)
        )
    elif action.startswith("groups:"):
        page = int(action.split(":")[1])
        users = await db(store.users)
        counts = Counter(r.get("group") or "Без группы" for r in users.values()).most_common()
        faculties = sorted(set(context.bot_data["parsed"].get("faculty", {}).values()))
        text = (
            "🎓 Факультеты · "
            + ", ".join(faculties)
            + "\nГруппы\n"
            + "\n".join(f"{g} · {n}" for g, n in counts[page * 25 : page * 25 + 25])
        )
        rows = page_navigation("adm:groups", page, len(counts), 25) + rows
    elif action == "delivery":
        state = await db(store.get, "cast")
        if state.get("status") not in ("sending", "deleting"):
            state = await db(store.get, "last")
        text = "Рассылок пока нет."
        if state:
            counts = await db(store.counts, state["id"])
            text = (
                delivery_report(counts)
                + "\n"
                + state["target"]
                + " · "
                + datetime.fromtimestamp(state["started"], TZ).strftime("%d.%m %H:%M")
            )
            if counts.get("sent") and state["status"] == "done" and epoch() - state["started"] < 172800:
                rows.insert(0, [("Удалить объявление…", "adm:ask:" + state["id"])])
    elif action.startswith(("ask:", "erase:")):
        ident = action.split(":")[1]
        state = await db(store.get, "last")
        if (
            not state
            or state["id"] != ident
            or str(state["owner"]) != owner_id()
            or epoch() - state["started"] >= 172800
            or await db(store.get, "cast")
        ):
            text = "Операция недоступна. Проверь срок и незавершённые рассылки."
        elif action.startswith("ask:"):
            text = (
                "Удалить последнее объявление у получателей? Это необратимо.\n"
                + html.unescape(re.sub("<[^>]*>", "", state["text"]))[:500]
            )
            rows.insert(0, [("Да, удалить", "adm:erase:" + ident)])
        else:
            state.update(status="deleting", resume_at=0)
            await db(store.put, "cast", state)
            text = "Удаление запущено."
    else:
        return
    if query and query.data.startswith("adm:groups:"):
        await query.edit_message_text(text, reply_markup=keyboard(*rows))
    else:
        await update.effective_message.reply_text(text, reply_markup=keyboard(*rows))


async def moderation(update, context):
    if not private_owner(update):
        return
    msg = update.effective_message
    target = context.args[0] if len(context.args) == 1 else ""
    if not target.isdecimal() or target == owner_id():
        return await msg.reply_text("Укажи ID другого пользователя.")
    async with user_lock(target) if user_lock(target) is not user_lock(owner_id()) else nullcontext():
        users = await db(store.users, target)
        if target not in users:
            return await msg.reply_text("Такого пользователя нет.")
        block = msg.text.split()[0].split("@")[0] == "/block"
        users[target]["blocked"] = block
        await db(store.save, users)
        await db(store.log, ("Блокировка " if block else "Разблокировка ") + target)
    await msg.reply_text("Доступ закрыт." if block else "Доступ восстановлен.")


async def status_cmd(update, context):
    if not private_owner(update):
        await update.message.reply_text("Команда доступна владельцу бота. Узнать свой Telegram ID: /myid.")
        return
    info = context.bot_data
    jobs = context.job_queue.get_jobs_by_name("minute_schedule_dispatch")
    tick = info.get("last_dispatch")
    await update.message.reply_text(
        f"Версия {info['version']}\nРасписание: {os.path.basename(EXCEL_FILE)}\n"
        f"Дата файла: {info['excel_modified']:%d.%m.%Y %H:%M}\n"
        f"Загружено {info['loaded']:%d.%m.%Y %H:%M:%S} (Волгоград)\n"
        f"Групп: {len(info['parsed']['groups'])}\n"
        f"Преподавателей: {len(info['parsed'].get('teachers', {}))}\n"
        f"{info.get('sync', 'Обновление каталога ожидается')}\n"
        f"Планировщик: {'работает' if jobs and context.job_queue.scheduler.running else 'остановлен'}\n"
        f"Последняя проверка: {tick.strftime('%H:%M:%S') if tick else 'ожидается'}"
    )


def message_pages(text, limit=3500):
    if len(text) <= limit:
        return [text]
    pages, tags = [], []
    page = ""
    # Screens use only bold and italic HTML. Keep formatting balanced across pages.
    for part in re.findall(r"</?[bi]>|&(?:\w+|#\d+|#x[\da-fA-F]+);|[^<&\s]{1,500}|\s+|.", text, re.S):
        if len(page) + len(part) > limit:
            pages.append(page + "".join(f"</{tag}>" for tag in reversed(tags)))
            page = "".join(f"<{tag}>" for tag in tags)
        page += part
        if part in ("<b>", "<i>"):
            tags.append(part[1])
        elif part in ("</b>", "</i>"):
            tags.pop()
    if page:
        pages.append(page + "".join(f"</{tag}>" for tag in reversed(tags)))
    return pages


async def show_page(bot, chat_id, rec, pages, markup, index):
    if len(pages) > 1:
        nav = page_navigation("screen", index, len(pages), 1)
        rows = list(markup.inline_keyboard) if markup else []
        markup = InlineKeyboardMarkup(list(keyboard(*nav).inline_keyboard) + rows)
    if (
        markup
        and int(chat_id) > 0
        and any(
            b.callback_data in ("schedule", "lookup:group") for row in markup.inline_keyboard for b in row
        )
    ):
        markup = with_mini(markup)
    old = rec.get("last_bot_message_ids") or []
    kwargs = dict(chat_id=chat_id, text=pages[index], parse_mode="HTML", reply_markup=markup)
    if old:
        try:
            await bot.edit_message_text(message_id=old[-1], **kwargs)
            return old[-1]
        except BadRequest as exc:
            reason = str(exc).lower()
            if "message is not modified" in reason:
                return old[-1]
            if not any(
                msg in reason
                for msg in (
                    "message to edit not found",
                    "message can't be edited",
                    "message can not be edited",
                )
            ):
                raise
    msg = await bot.send_message(**kwargs)
    return msg.message_id


async def send_long_message(bot, chat_id, text, reply_markup=None, users=None, uid=None, rec=None):
    pages = message_pages(text)
    if rec is None:
        ids = []
        for i, page in enumerate(pages):
            msg = await bot.send_message(
                chat_id=chat_id,
                text=page,
                parse_mode="HTML",
                reply_markup=reply_markup if i == len(pages) - 1 else None,
            )
            ids.append(msg.message_id)
        return ids
    mid = await show_page(bot, chat_id, rec, pages, reply_markup, 0)
    if len(pages) > 1:
        rec["screen_pages"] = {"pages": pages, "markup": reply_markup.to_dict() if reply_markup else None}
    else:
        rec.pop("screen_pages", None)
    rec["last_bot_message_ids"] = [mid]
    users[uid] = rec
    await db(store.save, users)
    return [mid]


WELCOME = (
    "🎓 <b>Привет! Это «Шарага» · ВолгГТУ</b>\n\n"
    "Во сколько первая пара? В какой аудитории? Когда выходить из дома? "
    "Всё это можно проверить в Mini App.\n\n"
    "Там же — экзамены, заметки, поиск преподавателей и общий чат.\n\n"
    "<b>Открой Mini App и выбери свою группу.</b> "
    "В следующий раз расписание откроется сразу.\n\n"
    "Меню в чате — /menu"
)


async def start_cmd(update, context):
    await menu_cmd(update, context, first_start=True)


async def menu_cmd(update, context, *, first_start=False):
    users = await db(store.users, str(update.effective_user.id))
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    previous = users.get(uid, {})
    welcome = (first_start and update.effective_chat.type == "private"
               and not previous.get("welcome_seen") and not previous.get("group")
               and str(previous.get("chat_id")) != uid)
    rec = get_user_record(users, uid, chat_id)
    if not update.callback_query:
        rec["last_bot_message_ids"] = []
    rec.update(awaiting_time=False, awaiting_sem_note=None)
    rec.pop("input_mode", None)
    if update.message:
        await delete_message_safe(context.bot, chat_id, update.message.message_id)
    if first_start and update.effective_chat.type == "private" and previous.get("group") and not previous.get("welcome_seen") and await db(store.get, "sharaga_active_id"):
        rec["welcome_seen"] = True
        text = ("🎓 <b>Добро пожаловать в «Шарагу»!</b>\n\n"
                "Твоя группа, заметки и настройки сохранены. Открой Mini App, чтобы продолжить.")
        kb = with_mini(keyboard([("В меню", "back_menu")]))
        await send_long_message(context.bot, chat_id, text, kb, users, uid, rec)
        return
    if welcome:
        rec["welcome_seen"] = True
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(
            "Открыть Mini App  ↗", web_app=WebAppInfo(mini.URL)
        )]])
        await send_long_message(context.bot, chat_id, WELCOME, kb, users, uid, rec)
        return
    text, kb = home_screen(context.bot_data["parsed"], rec, datetime.now(TZ))
    await send_long_message(context.bot, chat_id, text, kb, users, uid, rec)


async def text_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    txt = " ".join(update.message.text.split()).strip()
    if not txt:
        return
    users = await db(store.users, str(update.effective_user.id))
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    if not update.callback_query:
        rec["last_bot_message_ids"] = []
    parsed = context.bot_data["parsed"]

    await delete_message_safe(context.bot, chat_id, update.message.message_id)

    mode = rec.get("input_mode")
    if txt == "1" and not rec.get("awaiting_sem_note") and not mode and not rec.get("awaiting_time"):
        return await send_long_message(
            context.bot, chat_id, *home_screen(parsed, rec, datetime.now(TZ)), users=users, uid=uid, rec=rec
        )
    if mode in {"teacher", "group", "gap"}:
        rec["directory"] = [mode, txt]
        text, kb = directory_results(parsed, rec)
        await send_long_message(context.bot, chat_id, text, kb, users, uid, rec)
        return
    if mode == "search" and rec.get("group"):
        answer = subject_search(parsed, rec["group"], rec.get("subgroup"), txt, datetime.now(TZ))
        await send_long_message(
            context.bot, chat_id, answer, reply_markup=back_to("schedule"), users=users, uid=uid, rec=rec
        )
        return
    if mode in {"date", "deadline_time"}:
        kb = back_only_keyboard()
        if mode == "date":
            day = read_date(txt, datetime.now(TZ).year)
            text = "Введи существующую дату в формате ДД.ММ.ГГГГ."
            if day:
                rec.pop("input_mode")
                text = format_day_text(parsed, rec["group"], day, "Расписание", rec.get("subgroup"))
                kb = back_to("schedule")
        else:
            t = parse_time_str(txt)
            text = "Введи время по Волгограду в формате ЧЧ:ММ."
            if t:
                rec.pop("input_mode")
                rec["deadline_time"] = format_time_str(t)
                text, kb = alert_settings(rec)
        await send_long_message(context.bot, chat_id, text, reply_markup=kb, users=users, uid=uid, rec=rec)
        return

    sem_ctx = rec.get("awaiting_sem_note")
    if isinstance(sem_ctx, dict):
        sem_group = sem_ctx.get("group") or rec.get("group")
        h_key = sem_ctx.get("h_key")
        subj_name = parsed.get("subject_index", {}).get(sem_group, {}).get(h_key)
        if sem_group and subj_name:
            sem_notes = rec.setdefault("sem_notes", {})
            g_notes = sem_notes.setdefault(sem_group, {})
            s_notes = g_notes.setdefault(subj_name, [])
            if sem_ctx.get("dated"):
                raw_date, _, body = txt.partition(" ")
                today = datetime.now(TZ)
                due = read_date(raw_date, today.year)
                if not body or not due or due.date() < today.date():
                    await send_long_message(
                        context.bot,
                        chat_id,
                        "Введи сегодняшнюю или будущую дату и текст заметки.",
                        reply_markup=back_only_keyboard(),
                        users=users,
                        uid=uid,
                        rec=rec,
                    )
                    return
                s_notes.append({"text": body, "due": due.date().isoformat(), "id": uuid4().hex})
            else:
                s_notes.append(txt)
            rec["awaiting_sem_note"] = None
            await send_long_message(
                context.bot,
                chat_id,
                format_semwork_subject_text(sem_group, subj_name, s_notes),
                reply_markup=semwork_subject_keyboard(h_key, True),
                users=users,
                uid=uid,
                rec=rec,
            )
            return

    parsed_t = parse_time_str(txt)
    if rec.get("awaiting_time"):
        if parsed_t is not None:
            formatted_t = format_time_str(parsed_t)
            rec["send_time"] = formatted_t
            rec["awaiting_time"] = False
            await send_long_message(
                context.bot,
                chat_id,
                alert_settings(rec)[0],
                reply_markup=alert_settings(rec)[1],
                users=users,
                uid=uid,
                rec=rec,
            )
            return
        if rec.get("awaiting_time"):
            await send_long_message(
                context.bot,
                chat_id,
                format_time_prompt_text(rec.get("send_time")),
                reply_markup=time_keyboard(),
                users=users,
                uid=uid,
                rec=rec,
            )
            return

    group = rec.get("group")
    if not group:
        await send_long_message(
            context.bot,
            chat_id,
            "Выбери группу:",
            reply_markup=groups_keyboard(parsed["groups"]),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    text, kb = home_screen(parsed, rec, datetime.now(TZ))
    await send_long_message(
        context.bot,
        chat_id,
        text,
        reply_markup=kb,
        users=users,
        uid=uid,
        rec=rec,
    )


async def group_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    parsed = context.bot_data["parsed"]
    users = await db(store.users, str(update.effective_user.id))
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    if not update.callback_query:
        rec["last_bot_message_ids"] = []
    rec["awaiting_time"] = False
    rec["awaiting_sem_note"] = None
    rec.pop("input_mode", None)
    rec["awaiting_time"] = False

    if update.message:
        await delete_message_safe(context.bot, chat_id, update.message.message_id)

    await send_long_message(
        context.bot,
        chat_id,
        "Выбери группу:",
        reply_markup=groups_keyboard(parsed["groups"]),
        users=users,
        uid=uid,
        rec=rec,
    )


async def today_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    users = await db(store.users, str(update.effective_user.id))
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    if not update.callback_query:
        rec["last_bot_message_ids"] = []
    rec["awaiting_sem_note"] = None
    rec.pop("input_mode", None)
    rec["awaiting_time"] = False

    if update.message:
        await delete_message_safe(context.bot, chat_id, update.message.message_id)

    group = rec.get("group")
    if not group:
        await send_long_message(
            context.bot,
            chat_id,
            "Сначала выбери группу через /start.",
            users=users,
            uid=uid,
            rec=rec,
        )
        return
    text = format_day_text(
        context.bot_data["parsed"], group, datetime.now(TZ), "Сегодня", rec.get("subgroup")
    )
    await send_long_message(
        context.bot,
        chat_id,
        text,
        reply_markup=main_menu_keyboard(),
        users=users,
        uid=uid,
        rec=rec,
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    try:
        await query.answer()
    except BadRequest as exc:
        reason = str(exc).lower()
        if "query is too old" in reason or "query id is invalid" in reason:
            return
        raise
    except TimedOut:
        # The acknowledgement may have arrived. Handle this update once.
        pass
    parsed = context.bot_data["parsed"]
    uid = str(query.from_user.id)
    chat_id = query.message.chat_id
    clicked_msg_id = query.message.message_id
    data = query.data

    users = await db(store.users, str(update.effective_user.id))
    rec = get_user_record(users, uid, chat_id)
    if not update.callback_query:
        rec["last_bot_message_ids"] = []

    if clicked_msg_id not in rec.get("last_bot_message_ids", []):
        rec["last_bot_message_ids"] = []
        if data.startswith(("screen:", "sem_clear:", "done:", "finish:", "pick:", "directory:")):
            data = "back_menu"
    if data.startswith("screen:"):
        state = rec.get("screen_pages")
        if state and clicked_msg_id in rec.get("last_bot_message_ids", []):
            page = int(data.split(":")[1])
            if 0 <= page < len(state["pages"]):
                kb = InlineKeyboardMarkup.de_json(state["markup"], context.bot) if state["markup"] else None
                mid = await show_page(context.bot, chat_id, rec, state["pages"], kb, page)
                rec["last_bot_message_ids"] = [mid]
                users[uid] = rec
                await db(store.save, users)
        return
    if data == "open_home":
        rec["last_bot_message_ids"] = []
        data = "back_menu"

    rec.pop("input_mode", None)
    rec["awaiting_time"] = False
    rec["awaiting_sem_note"] = None
    if data == "sources":
        labels = [
            "ФТКМ",
            "ФЭВТ",
            "ФАТ",
            "ФАСТиВ",
            "ФТПП",
            "ФЭУ",
            "ХТФ",
            "Магистратура",
            "Вечерний · Кировский",
            "Вечерний · Красноармейский",
            "ФПИК",
            "Аспирантура",
        ]
        buttons = [InlineKeyboardButton(label, url=CATALOG + dep) for label, dep in zip(labels, DEPARTMENTS)]
        rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
        rows.append([InlineKeyboardButton("В меню", callback_data="back_menu")])
        await send_long_message(
            context.bot,
            chat_id,
            "Расписания на сайте ВолгГТУ · выбери раздел.",
            InlineKeyboardMarkup(rows),
            users,
            uid,
            rec,
        )
        return
    if data.startswith("pick:"):
        name = next((g for g in parsed["groups"] if subject_key("group", g) == data[5:]), None)
        data = "set_group:" + name if name else "change_group"
    if data.startswith(("lookup:", "directory:", "teacher:", "gap:")):
        action, value = data.split(":", 1)
        kb = back_to("back_menu")
        text = "Список изменился. Открой поиск заново."
        if action == "lookup" and value in {"teacher", "group", "gap"}:
            rec["input_mode"] = value
            text = {
                "teacher": "Введи фамилию преподавателя или её часть.",
                "group": "Введи номер или часть названия группы.",
                "gap": "Введи вторую группу. Найду общие окна от 30 минут между парами за ближайшие 14 дней.",
            }[value]
        elif action == "directory" and value.isdecimal():
            rec["input_mode"] = rec.get("directory", ["group"])[0]
            text, kb = directory_results(parsed, rec, int(value))
        elif action == "teacher" and re.fullmatch(r"[a-f0-9]{10}:-?\d{1,3}", value):
            key, offset = value.split(":")
            name = next((n for n in parsed["teachers"] if subject_key("teacher", n) == key), None)
            if name:
                text, kb = teacher_week(parsed, name, datetime.now(TZ), int(offset))
        elif action == "gap" and rec.get("group"):
            other = next((g for g in parsed["groups"] if subject_key("group", g) == value), None)
            if other:
                text = shared_breaks(parsed, rec, other, datetime.now(TZ))
                kb = back_to("schedule")
        await send_long_message(context.bot, chat_id, text, kb, users, uid, rec)
        return
    if data in {"remaining", "search", "updates:on", "updates:off"} or data.startswith(
        ("tasks:", "changes:", "done:", "finish:")
    ):
        group = rec.get("group")
        kb = back_to("back_menu")
        now = datetime.now(TZ)
        if data.startswith("updates:"):
            rec["change_alerts"] = data == "updates:on"
            rec["seen_revision"] = parsed.get("revision", {}).get("id")
            text, kb = alert_settings(rec)
        elif not group:
            text, kb = "Сначала выбери группу.", groups_keyboard(parsed["groups"])
        elif data == "remaining":
            text = remaining_today(parsed, group, now, rec.get("subgroup"))
            kb = back_to("schedule")
        elif data == "search":
            rec["input_mode"] = "search"
            text = "Напиши название предмета или его часть, например «метрология»."
            kb = back_to("schedule")
        elif data.startswith("changes:"):
            text, kb = changed_schedule(parsed, rec, now, int(data.split(":")[1]))
        else:
            page = 0 if data.startswith("finish:") else int(data.rsplit(":", 1)[1])
            if data.startswith(("done:", "finish:")):
                ident = data.split(":")[1]
                for notes in rec.get("sem_notes", {}).get(group, {}).values():
                    for note in notes:
                        if isinstance(note, dict) and note.get("id") == ident:
                            note["done"] = True
            if data.startswith("finish:"):
                text, kb = section_screen("works", parsed, rec, now)
            else:
                text, kb = personal_deadlines(rec, page)
        await send_long_message(context.bot, chat_id, text, reply_markup=kb, users=users, uid=uid, rec=rec)
        return

    if data in {
        "alerts",
        "lead_menu",
        "deadline_menu",
        "subgroups",
        "view:next",
        "view:date",
    } or data.startswith(("lead:", "subgroup:", "deadline:", "dated_note:")):
        group = rec.get("group")
        text, kb = alert_settings(rec)
        if data == "lead_menu":
            text = "<b>Напоминание перед парой</b>\nЗа сколько минут прислать предмет и аудиторию?"
            kb = keyboard(
                [("За 5 мин", "lead:5"), ("За 10 мин", "lead:10"), ("За 15 мин", "lead:15")],
                [("Выключить перед парами", "lead:0")],
                [("Назад", "alerts")],
            )
        elif data.startswith("lead:"):
            value = data.split(":")[1]
            if value in {"0", "5", "10", "15"}:
                rec["lead_minutes"] = int(value)
            text, kb = alert_settings(rec)
        elif data == "deadline_menu":
            rec["input_mode"] = "deadline_time"
            text = "<b>Дедлайны</b>\nНапиши время напоминания за день до срока по Волгограду, например 18:00."
            kb = keyboard([("Выключить напоминания о дедлайнах", "deadline:off")], [("Назад", "alerts")])
        elif data == "deadline:off":
            rec["deadline_time"] = None
            text, kb = alert_settings(rec)
        elif not group and data != "alerts":
            text, kb = "Сначала выбери группу.", groups_keyboard(parsed["groups"])
        elif data == "subgroups":
            selected = rec.get("subgroup") or "обе"
            text = (
                f"<b>{html.escape(group)} · подгруппа</b>\nСейчас выбрано: {selected}. Общие пары видны всем."
            )
            kb = keyboard(
                [("Первая", "subgroup:1"), ("Вторая", "subgroup:2")],
                [("Обе подгруппы", "subgroup:0")],
                [("Назад", "settings")],
            )
        elif data.startswith("subgroup:"):
            value = data.split(":")[1]
            if value in {"0", "1", "2"}:
                rec["subgroup"] = int(value) or None
            text, kb = section_screen("settings", parsed, rec, datetime.now(TZ))
        elif data == "view:next":
            text = next_lesson_text(parsed, group, datetime.now(TZ), rec.get("subgroup"))
            kb = back_to("schedule")
        elif data == "view:date":
            rec["input_mode"] = "date"
            text, kb = "Напиши дату в формате ДД.ММ или ДД.ММ.ГГГГ.", back_to("schedule")
        elif data.startswith("dated_note:"):
            key = data.split(":")[1]
            if key not in parsed["subject_index"].get(group, {}):
                return
            rec["awaiting_sem_note"] = {"group": group, "h_key": key, "dated": True}
            text = (
                "<b>Заметка с дедлайном</b>\nПришли дату и текст одним сообщением, "
                "например <i>18.12.2026 Сдать отчёт</i>.\n"
                "Напоминания включаются отдельно в разделе «Уведомления»."
            )
            kb = back_only_keyboard()
        await send_long_message(context.bot, chat_id, text, reply_markup=kb, users=users, uid=uid, rec=rec)
        return

    if data in {"back_menu", "schedule", "works", "settings"}:
        text, kb = section_screen(data, parsed, rec, datetime.now(TZ))
        await send_long_message(context.bot, chat_id, text, kb, users, uid, rec)
        return

    if data == "menu_support":
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        await send_long_message(
            context.bot,
            chat_id,
            format_support_text(),
            reply_markup=support_keyboard(),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    if data == "menu_time":
        rec["awaiting_time"] = True
        rec["awaiting_sem_note"] = None
        await send_long_message(
            context.bot,
            chat_id,
            format_time_prompt_text(rec.get("send_time")),
            reply_markup=time_keyboard(),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    if data == "set_time:off":
        rec["send_time"] = None
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        await send_long_message(
            context.bot,
            chat_id,
            alert_settings(rec)[0],
            reply_markup=alert_settings(rec)[1],
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    if data == "change_group":
        rec.pop("directory", None)
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        await send_long_message(
            context.bot,
            chat_id,
            "Выбери группу:",
            reply_markup=groups_keyboard(parsed["groups"]),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    if data.startswith("set_group:"):
        rec.pop("directory", None)
        group = data.split(":", 1)[1]
        if group not in parsed["groups"]:
            return
        if group != rec.get("group"):
            rec["subgroup"] = None
        rec["group"] = group
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        today_text, kb = home_screen(parsed, rec, datetime.now(TZ))
        await send_long_message(
            context.bot,
            chat_id,
            today_text,
            reply_markup=kb,
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    group = rec.get("group")
    if not group:
        await send_long_message(
            context.bot,
            chat_id,
            "Выбери группу:",
            reply_markup=groups_keyboard(parsed["groups"]),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    if data == "menu_semwork":
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        await send_long_message(
            context.bot,
            chat_id,
            format_semwork_list_text(parsed, group, rec),
            reply_markup=semwork_subjects_keyboard(parsed, group),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    if data.startswith("sem_subj:"):
        h_key = data.split(":", 1)[1]
        subj_name = parsed.get("subject_index", {}).get(group, {}).get(h_key)
        if not subj_name:
            await send_long_message(
                context.bot,
                chat_id,
                format_semwork_list_text(parsed, group, rec),
                reply_markup=semwork_subjects_keyboard(parsed, group),
                users=users,
                uid=uid,
                rec=rec,
            )
            return

        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = {"group": group, "h_key": h_key}
        notes = ((rec.get("sem_notes") or {}).get(group) or {}).get(subj_name) or []
        await send_long_message(
            context.bot,
            chat_id,
            format_semwork_subject_text(group, subj_name, notes),
            reply_markup=semwork_subject_keyboard(h_key, bool(notes)),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    if data.startswith("sem_clear:"):
        h_key = data.split(":", 1)[1]
        subj_name = parsed.get("subject_index", {}).get(group, {}).get(h_key)
        if subj_name:
            sem_notes = rec.setdefault("sem_notes", {})
            g_notes = sem_notes.setdefault(group, {})
            g_notes[subj_name] = []
        rec["awaiting_sem_note"] = {"group": group, "h_key": h_key}
        await send_long_message(
            context.bot,
            chat_id,
            format_semwork_subject_text(group, subj_name or "Предмет", []),
            reply_markup=semwork_subject_keyboard(h_key, False),
            users=users,
            uid=uid,
            rec=rec,
        )
        return

    rec["awaiting_sem_note"] = None
    now = datetime.now(TZ)
    if data in ("view:today", "view:tomorrow") or re.fullmatch(r"day:-?\d{1,4}", data):
        offset = int(data[4:]) if data.startswith("day:") else int(data == "view:tomorrow")
        offset = max(-365, min(365, offset))
        label = {-1: "Вчера", 0: "Сегодня", 1: "Завтра"}.get(offset, "Расписание")
        text = format_day_text(parsed, group, now + timedelta(days=offset), label, rec.get("subgroup"))
        kb = day_keys(offset)
    elif data == "view:week":
        text = format_week_text(parsed, group, now, rec.get("subgroup"))
        kb = keyboard(
            [("Сегодня", "view:today"), ("Завтра", "view:tomorrow")],
            [("‹ Расписание", "schedule"), ("⌂ Главная", "back_menu")],
        )
    elif data == "view:exams" or data.startswith(("exam:", "exlist:")):
        text, kb = exam_screen(context.bot_data.get("exams", {}), group, data)
    else:
        users[uid] = rec
        await db(store.save, users)
        return

    await send_long_message(
        context.bot,
        chat_id,
        text,
        reply_markup=kb,
        users=users,
        uid=uid,
        rec=rec,
    )


def due_notifications(parsed, rec, now):
    group = rec.get("group")
    subgroup = rec.get("subgroup")
    revision = parsed.get("revision", {})
    if rec.get("change_alerts") and revision.get("id") != rec.get("seen_revision"):
        changes = list(visible_changes(revision, group, subgroup, now))
        if changes:
            yield (
                "revision-" + revision["id"],
                "<b>Обновилось расписание</b>\n\n"
                + "\n\n".join(changes[:2])
                + "\n\nВсе изменения — в разделе «Изменения расписания».",
            )
    if group not in parsed["groups"]:
        return
    if not any(rec.get(key) for key in ("send_time", "lead_minutes", "deadline_time")):
        return
    daily = parse_time_str(rec.get("send_time"))
    lead = rec.get("lead_minutes")
    reminder = parse_time_str(rec.get("deadline_time"))
    if not lead and not (reminder and now.time() >= reminder):
        if not daily or not timedelta(0) <= now - datetime.combine(now.date(), daily, TZ) < timedelta(
            minutes=10
        ):
            return
    lessons = get_active_lessons_for_date(parsed, group, now, subgroup)
    if daily and resolve_week_key(parsed, now, group) and (now.weekday() < 5 or lessons):
        when = datetime.combine(now.date(), daily, TZ)
        if when <= now < when + timedelta(minutes=10):
            yield "daily", format_day_text(parsed, group, now, "Сегодня", subgroup)
    lead = rec.get("lead_minutes", 0)
    if lead:
        slots = {}
        for item in lessons:
            start, _ = lesson_bounds(now, item)
            if start - timedelta(minutes=lead) <= now < start:
                slots.setdefault(start, []).append(format_pair_block(item))
        for start, cards in slots.items():
            yield f"pair-{group}-{start:%H%M}", "<b>Скоро пара</b>\n" + "\n".join(cards)
    reminder = parse_time_str(rec.get("deadline_time"))
    if reminder and now.time() >= reminder:
        tomorrow = (now.date() + timedelta(days=1)).isoformat()
        for subject, notes in rec.get("sem_notes", {}).get(group, {}).items():
            for note in notes:
                if isinstance(note, dict) and note.get("due") == tomorrow and not note.get("done"):
                    yield (
                        "due-" + note["id"],
                        "<b>Завтра дедлайн</b>\n"
                        + html.escape(subject)
                        + "\n"
                        + html.escape(note_label(note)),
                    )


def user_report(users, now, page):
    members = [(uid, rec) for uid, rec in users.items() if uid.isdecimal() and isinstance(rec, dict)]
    members.sort(key=lambda member: (-member[1].get("last_seen", 0), int(member[0])))
    seen = [rec["last_seen"] for _, rec in members if rec.get("last_seen")]
    groups = {}
    for _, rec in members:
        group = rec.get("group") or "Без группы"
        groups[group] = groups.get(group, 0) + 1
    timestamp = now.timestamp()
    lines = ["<b>Пользователи бота</b>", f"Всего аккаунтов: <b>{len(members)}</b>"]
    for days, label in [(1, "24 часа"), (7, "7 дней"), (30, "30 дней")]:
        count = sum(timestamp - days * 86400 <= t <= timestamp for t in seen)
        lines.append(f"Активны за {label}: {count}")
    lines.append(f"Групп и категорий: {len(groups)} · подробнее в /admin")
    size = 10
    last_page = max(0, (len(members) - 1) // size)
    page = min(max(0, page), last_page)
    lines.extend(["", f"<b>Список · {page + 1}/{last_page + 1}</b>"])
    for uid, rec in members[page * size : (page + 1) * size]:
        name = " ".join((rec.get("display_name") or "Имя пока неизвестно").split())
        username = rec.get("username")
        label = html.escape(name) + (f" · @{html.escape(username)}" if username else "")
        t = rec.get("last_seen")
        seen_label = datetime.fromtimestamp(t, TZ).strftime("%d.%m.%Y %H:%M") if t else "пока нет данных"
        lines.append(f"{label}\nID {uid} · {html.escape(rec.get('group') or 'без группы')} · {seen_label}")
    lines.append("\nПоследнее действие · время Волгограда")
    nav = page_navigation("adminusers", page, len(members), size)
    return "\n".join(lines), keyboard(*nav) if nav else None


async def users_report(update, context):
    query = update.callback_query
    if not private_owner(update):
        if query:
            await query.answer("Только для владельца.")
        else:
            await update.effective_message.reply_text("Статистика доступна владельцу в личном чате.")
        return
    page = int(query.data.split(":")[1]) if query else 0
    text, markup = user_report(await db(store.users), datetime.now(TZ), page)
    if query:
        await query.answer()
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
        except BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise
    else:
        await update.effective_message.reply_text(text, parse_mode="HTML", reply_markup=markup)


# Serialise updates per account, not across unrelated Telegram chats.
locks = [asyncio.Lock() for _ in range(512)]
recent = OrderedDict()
backup_lock = asyncio.Lock()


def user_lock(uid):
    return locks[int(uid) % len(locks)]


def epoch():
    return int(datetime.now(TZ).timestamp())


def retry_seconds(exc):
    delay = exc.retry_after
    return (delay.total_seconds() if isinstance(delay, timedelta) else delay) + 1


def too_fast(uid, now):
    hits = [t for t in recent.pop(uid, []) if now - t < 3]
    limited = len(hits) >= 6
    if not limited:
        hits.append(now)
    recent[uid] = hits
    if len(recent) > 20000:
        recent.popitem(last=False)
    return limited


def serialized(handler):
    @wraps(handler)
    async def wrapped(update, context):
        user = update.effective_user
        if not user or user.is_bot:
            return
        uid = str(user.id)
        if too_fast(uid, asyncio.get_running_loop().time()):
            if update.callback_query:
                await update.callback_query.answer("Подожди пару секунд.")
            return
        async with user_lock(uid):
            users = await db(store.users, uid)
            if uid not in users:
                users[uid] = {"joined": epoch()}
            rec = users[uid]
            if rec.get("blocked") and uid != owner_id():
                if update.callback_query:
                    await update.callback_query.answer("Доступ ограничен.")
                return
            rec.update(last_seen=epoch(), display_name=user.full_name, username=user.username)
            if update.effective_chat.type == "private":
                rec.pop("unreachable", None)
            await db(store.save, users)
            if private_owner(update) and handler in (broadcast_cmd, moderation, users_report, status_cmd):
                await db(store.log, handler.__name__)
            return await handler(update, context)

    return wrapped


async def make_backup(context):
    async with backup_lock:
        now = datetime.now(TZ)
        count = await db(store.backup, now.date().isoformat())
        context.bot_data["backup"] = now.strftime("%d.%m %H:%M")
        return count


async def alert(context, reason):
    now = epoch()
    key = "alert:" + reason
    if now - context.bot_data.get(key, 0) < 1800:
        return
    context.bot_data[key] = now
    if owner_id():
        try:
            await context.bot.send_message(chat_id=int(owner_id()), text="⚠️ " + reason)
        except TelegramError:
            logging.warning("Не удалось уведомить владельца")
    try:
        await db(store.log, reason)
    except Exception:
        logging.warning("Журнал базы недоступен")


async def dispatch_one(context, uid):
    info = context.bot_data
    if info.get("pause_until", 0) > epoch():
        return
    async with user_lock(uid):
        users = await db(store.users, uid)
        rec = users.get(uid)
        if not rec or rec.get("blocked") or rec.get("unreachable") or str(rec.get("chat_id")) != uid:
            return
        parsed = info["parsed"]
        now = datetime.now(TZ)
        today = now.date().isoformat()
        sent = rec.get("sent_notifications", {})
        if sent.get("date") != today:
            sent = {"date": today, "keys": []}
        for key, text in due_notifications(parsed, rec, now):
            if key in sent["keys"]:
                continue
            # Reserve before sending. A timeout may happen after delivery.
            sent["keys"].append(key)
            rec["sent_notifications"] = sent
            previous = rec.get("seen_revision")
            if key.startswith("revision-"):
                rec["seen_revision"] = parsed["revision"]["id"]
            await db(store.save, users)
            try:
                await send_long_message(
                    context.bot, int(uid), text, reply_markup=keyboard([("Открыть меню", "open_home")])
                )
            except RetryAfter as exc:
                info["pause_until"] = epoch() + retry_seconds(exc)
                sent["keys"].remove(key)
                rec["seen_revision"] = previous
                await db(store.save, users)
                return
            except Forbidden:
                rec["unreachable"] = True
                await db(store.save, users)
                return
            except TelegramError as exc:
                await alert(context, "Сбой уведомления · " + type(exc).__name__)
                return


async def minute_dispatch_job(context):
    info = context.bot_data
    if "excel_signature" in info:
        stat = Path(EXCEL_FILE).stat()
        if (stat.st_mtime_ns, stat.st_size) != info["excel_signature"]:
            await reload_catalog(info)
    parsed = info["parsed"]
    snapshot = await db(store.subscribers)
    now = datetime.now(TZ)
    pending = []
    for i, (uid, rec) in enumerate(snapshot.items()):
        if i % 100 == 0:
            await asyncio.sleep(0)
        if not rec.get("chat_id") or rec.get("blocked") or rec.get("unreachable"):
            continue
        ledger = rec.get("sent_notifications", {})
        keys = ledger.get("keys", []) if ledger.get("date") == now.date().isoformat() else []
        if any(k not in keys for k, _ in due_notifications(parsed, rec, now)):
            pending.append(uid)
    for i in range(0, len(pending), 12):
        if info.get("pause_until", 0) > epoch():
            break
        results = await asyncio.gather(
            *(dispatch_one(context, uid) for uid in pending[i : i + 12]), return_exceptions=True
        )
        for error in results:
            if isinstance(error, Exception):
                await alert(context, "Ошибка планировщика · " + type(error).__name__)
    info["last_dispatch"] = datetime.now(TZ)


async def handle_bot_error(update, context):
    error = context.error
    log = logging.getLogger(__name__)
    if (
        update is None
        and getattr(context, "job", None) is None
        and isinstance(error, NetworkError)
        and not isinstance(error, BadRequest)
    ):
        reason = "Bad Gateway" if "bad gateway" in str(error).lower() else type(error).__name__
        log.warning("Сбой получения обновлений Telegram (%s). Повтор автоматический.", reason)
        return
    log.error("Ошибка обработки события Telegram", exc_info=error)
    await alert(context, "Ошибка бота · " + type(error).__name__)


async def start_web(app):
    try:
        await mini.start(app, sys.modules[__name__])
    except Exception as exc:
        logging.exception("Mini App · ошибка запуска %s", type(exc).__name__)


TARGET = "sharaga34_bot"


def activate_sharaga(bot_id):
    """Run before polling. Retain all user-owned data and invalidate old chat bindings."""
    marker = "sharaga_active_id"
    if store.get(marker):
        if store.get(marker) != bot_id:
            raise RuntimeError("Telegram ID нового бота не совпадает с сохранённым.")
        return
    if store.get("cast"):
        raise RuntimeError("Сначала заверши рассылку или отмени её черновик.")
    if not store.url:
        import sqlite3
        folder = store.path / "backups"
        folder.mkdir(exist_ok=True, mode=0o700)
        tmp = folder / ("transfer-" + uuid4().hex + ".tmp")
        with store.lock:
            snapshot = sqlite3.connect(tmp)
            try:
                os.chmod(tmp, 0o600)
                store.conn.backup(snapshot)
                if snapshot.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("Не удалось проверить резервную копию.")
                if snapshot.execute("SELECT 1 FROM sqlite_master WHERE name='campus_deleted'").fetchone():
                    snapshot.execute("PRAGMA secure_delete=ON")
                    snapshot.execute("DELETE FROM campus_deleted")
                    snapshot.commit()
            finally:
                snapshot.close()
        os.replace(tmp, folder / "pre-sharaga.sqlite3")
        print("Перенос · резервная копия проверена",flush=True)
    with store.transaction() as q:
        users = store.users_tx(q)
        for uid, rec in users.items():
            for key in ("chat_id","last_bot_message_ids","screen_pages","input_mode","awaiting_sem_note",
                        "awaiting_time","unreachable","directory","welcome_seen"):
                rec.pop(key,None)
            q("UPDATE profiles SET body=?,alerts=NULL WHERE uid=?", (json.dumps(rec,ensure_ascii=False),uid))
        q("DELETE FROM settings WHERE k IN ('last','cast','welcome_description_v1_default','welcome_description_v1_ru')")
        q("INSERT INTO settings(k,v) VALUES(?,?)",(marker,json.dumps(bot_id)))
    print("Перенос · профилей сохранено",len(users),flush=True)


async def select_bot():
    global BOT_TOKEN
    from telegram import Bot, MenuButtonWebApp
    candidate = os.environ.get("SHARAGA_TOKEN","").strip()
    active = store.get("sharaga_active_id")
    if not candidate and not active:
        return
    try:
        async with Bot(candidate or BOT_TOKEN) as target:
            if target.username.lower() != TARGET or (active and target.id != active):
                raise RuntimeError("Неверный бот")
            if not active:
                if (await target.get_webhook_info()).url:
                    raise RuntimeError("У бота есть активный webhook")
                await target.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Mini App",web_app=WebAppInfo(mini.URL)))
                await target.get_updates(timeout=0,limit=1)
                print("Перенос · проверены Telegram и Mini App @" + TARGET,flush=True)
                await db(activate_sharaga,target.id)
            BOT_TOKEN = candidate or BOT_TOKEN
            print("Активный бот @" + TARGET,flush=True)
    except Exception as exc:
        if active or store.get("sharaga_active_id") or not BOT_TOKEN:
            raise RuntimeError("Проверь токен нового бота в BotHost.") from None
        print("Перенос не выполнен, остаётся прежний бот · "+type(exc).__name__,flush=True)




MOVE_KEY = "legacy_move_notice_sharaga34_v1"
MOVE_TEXT = (
    "📢 <b>Мы переехали! Теперь мы — «Шарага | ВолгГТУ»</b>\n\n"
    "Вы писали, что прежнее название понравилось не всем. Мы вас услышали и сменили его. "
    "Спасибо за обратную связь!\n\n"
    "📍 <b>Новый бот — @sharaga34_bot</b>\n"
    "Группа, заметки и настройки сохранены. Чтобы снова получать уведомления, "
    "нажми «Перейти в Шарагу», а затем «Запустить».\n\n"
    "💬 Если и новое название тебе не по душе, напиши мне в личку — "
    "@vipkaza_x. Буду рад твоим идеям!"
)


def prepare_move():
    import sqlite3
    path = store.path / "backups" / "pre-sharaga.sqlite3"
    with store.transaction() as q:
        row = q("SELECT v FROM settings WHERE k=?", (MOVE_KEY,)).fetchone()
        if row:
            return json.loads(row[0])
        source = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            old = {k: json.loads(v) for k,v in source.execute("SELECT uid,body FROM profiles")}
        finally:
            source.close()
        if len(old) != 9:
            raise RuntimeError("Unexpected snapshot")
        current = store.users_tx(q)
        state = {str(uid): "ready" for uid in audience(old, {}, "all")
                 if str(uid) in current and not current[str(uid)].get("blocked")}
        q("INSERT INTO settings(k,v) VALUES(?,?)", (MOVE_KEY,json.dumps(state)))
        return state


def move_status(uid, expected, status):
    with store.transaction() as q:
        state = json.loads(q("SELECT v FROM settings WHERE k=?", (MOVE_KEY,)).fetchone()[0])
        if state.get(uid) != expected:
            return False
        if status == "pending":
            row = q("SELECT body FROM profiles WHERE uid=?", (uid,)).fetchone()
            if not row or json.loads(row[0]).get("blocked"):
                status = "skipped"
        state[uid] = status
        q("UPDATE settings SET v=? WHERE k=?", (json.dumps(state), MOVE_KEY))
        return status != "skipped"


async def move_notice(context):
    from telegram import Bot
    try:
        if context.bot.username.lower() != TARGET or await db(store.get,"sharaga_active_id") != context.bot.id:
            return
        state = await db(prepare_move)
        if "ready" in state.values():
            async with Bot(os.environ["BOT_TOKEN"].strip()) as old:
                if old.username.lower() != "vlgtuzalupa_bot" or old.id == context.bot.id:
                    raise RuntimeError("Legacy identity mismatch")
                markup = InlineKeyboardMarkup([[InlineKeyboardButton(
                    "Перейти в Шарагу ↗", url="https://t.me/sharaga34_bot?start=move")]])
                for uid,value in state.items():
                    if value != "ready" or not await db(move_status,uid,"ready","pending"):
                        continue
                    status = "uncertain"
                    for attempt in range(2):
                        try:
                            await old.send_message(chat_id=int(uid), text=MOVE_TEXT, parse_mode="HTML",
                                                   reply_markup=markup, disable_web_page_preview=True)
                            status = "sent"
                            break
                        except RetryAfter as exc:
                            status = "limited"
                            delay = exc.retry_after
                            seconds = delay.total_seconds() if hasattr(delay,"total_seconds") else delay
                            if attempt or seconds > 30:
                                break
                            await asyncio.sleep(seconds+1)
                            status = "uncertain"
                        except (Forbidden,BadRequest):
                            status = "unavailable"
                            break
                        except TelegramError:
                            break
                    await db(move_status,uid,"pending",status)
        state = await db(store.get,MOVE_KEY)
        counts = Counter(state.values())
        print(f"Переезд · адресатов {len(state)} · отправлено {counts['sent']} · недоступно {counts['unavailable']} · пропущено {counts['skipped']} · лимит {counts['limited']} · без подтверждения {counts['pending']+counts['uncertain']}",flush=True)
    except Exception as exc:
        print("Переезд · ошибка оповещения " + type(exc).__name__,flush=True)



def main() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    if not BOT_TOKEN and not os.getenv("SHARAGA_TOKEN"):
        raise RuntimeError("Укажи BOT_TOKEN в настройках хостинга.")
    count = store.init()
    loop.run_until_complete(select_bot())
    print(f"Хранилище {store.backend} · профилей {count}", flush=True)
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(start_web)
        .post_shutdown(mini.stop)
        .concurrent_updates(16)
        .rate_limiter(AIORateLimiter(overall_max_rate=23, max_retries=1))
        .build()
    )
    if not owner_id():
        print("Админ-панель закрыта. Задайте ADMIN_USER_ID в настройках.", flush=True)
    app.add_error_handler(handle_bot_error)
    app.bot_data.update(load_schedule_version(EXCEL_FILE, DATA / "schedule_history.json"))
    parsed = app.bot_data["parsed"]
    app.bot_data["version"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:10]

    app.add_handler(CommandHandler("admin", serialized(admin)))
    app.add_handler(
        CallbackQueryHandler(
            serialized(admin),
            pattern=r"^adm:(home|help|groups:\d+|security|backup|health|log|delivery|(?:ask|erase):[a-f0-9]{32})$",
        )
    )
    app.add_handler(CommandHandler(["block", "unblock"], serialized(moderation)))
    app.add_handler(
        MessageHandler(
            filters.PHOTO & filters.CaptionRegex(r"^/broadcast(?:\s|$)"), serialized(broadcast_cmd)
        )
    )
    app.add_handler(CommandHandler("start", serialized(start_cmd)))
    app.add_handler(CommandHandler(["menu", "app"], serialized(menu_cmd)))
    app.add_handler(CommandHandler("group", serialized(group_cmd)))
    app.add_handler(CommandHandler("today", serialized(today_cmd)))
    app.add_handler(CommandHandler("broadcast", serialized(broadcast_cmd)))
    app.add_handler(
        CallbackQueryHandler(serialized(broadcast_button), pattern=r"^cast:(send|cancel):[0-9a-f]{32}$")
    )
    app.add_handler(CommandHandler("myid", serialized(myid_cmd)))
    app.add_handler(CommandHandler("users", serialized(users_report)))
    app.add_handler(CallbackQueryHandler(serialized(users_report), pattern=r"^adminusers:[0-9]+$"))
    app.add_handler(CommandHandler("status", serialized(status_cmd)))
    app.add_handler(CallbackQueryHandler(serialized(callback_handler)))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, serialized(text_menu_handler)))

    app.bot_data["exams"] = read_exams()
    teacher_exams(parsed, app.bot_data["exams"])
    app.job_queue.run_once(move_notice, when=3, name='legacy_move_once')
    app.job_queue.run_once(make_backup, when=5, name="startup_backup")
    app.job_queue.run_daily(make_backup, time=time(3, 10, tzinfo=TZ), name="daily_backup")
    app.job_queue.run_repeating(refresh_exams, interval=21600, first=10, name="exam_refresh")
    app.job_queue.run_repeating(refresh_catalog, interval=21600, first=3, name="catalog_refresh")
    app.job_queue.run_repeating(
        broadcast_tick,
        interval=2,
        first=2,
        name="owner_broadcast",
        job_kwargs={"max_instances": 1, "coalesce": True},
    )
    app.job_queue.run_repeating(
        minute_dispatch_job,
        interval=20,
        first=1,
        name="minute_schedule_dispatch",
        job_kwargs={"coalesce": True, "max_instances": 1, "misfire_grace_time": 60},
    )
    print(f"Запущено. Групп: {len(parsed['groups'])}", flush=True)
    app.run_polling(bootstrap_retries=5)


if __name__ == "__main__":
    main()

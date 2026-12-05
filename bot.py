import asyncio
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
USERS_FILE = os.path.join(BOT_DIR, "users.json")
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


def _iter_dates_in_range(
    d1: int, m1: int, d2: int, m2: int, year: int = 2026
) -> list[tuple[int, int]]:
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


def load_users() -> dict:
    if os.path.exists(USERS_FILE):
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_users(data: dict) -> None:
    tmp = str(USERS_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, USERS_FILE)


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


def read_lesson(sheet, row, col, right, slots, index, group_left, group_right, shared):
    subject = cell_text(sheet, row, col)
    sport = subject == "ФИЗИЧЕСКАЯ КУЛЬТУРА"
    left = max(col, group_left) if sport else col
    stop = min(right, group_right) if sport else right
    last = index
    # Some entries put dates and the teacher in the next pair's rows.
    if index + 1 < len(slots):
        second = slots[index + 1]
        continuation = [cell_text(sheet, r, c) for r in range(second, second + 3)
                        for c in range(left, stop)]
        if any(v and v not in {".", "`"} for v in continuation) and not any(
            subject_title(v) for v in continuation
        ):
            last += 1
    first_hour = int(normalize_pair_key(cell_text(sheet, row, 5)).split("-")[0])
    last_hour = int(normalize_pair_key(cell_text(sheet, slots[last], 5)).split("-")[1])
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
        return [dict(base, subgroup=(c-group_left)//2+1, dates=days) for c, days in dates]
    return [dict(base, subgroup=half, dates=[d for _, days in dates for d in days])]


def parse_schedule(filepath: str, raw=None) -> dict:
    book = xlrd.open_workbook(filepath, file_contents=raw, formatting_info=True)
    sheet = book.sheet_by_name("Лист1")
    year = int(re.search(r"(20\d\d)\s*-\s*20\d\d", cell_text(sheet, 0, 6))[1])
    merges = {(r, c): end for r, _, c, end in sheet.merged_cells}
    groups = {cell_text(sheet, 10, c): (c, merges[(10, c)])
              for c in range(6, sheet.ncols) if cell_text(sheet, 10, c)}
    starts = [r for r in range(sheet.nrows) if cell_text(sheet, r, 4) in DAYS_RU]
    data = {g: {} for g in groups}
    subjects = {g: [] for g in groups}
    calendar = {}
    week_num = 0
    for start in starts:
        day = cell_text(sheet, start, 4)
        if day == DAYS_RU[0]:
            week_num += 1
        week = f"неделя {week_num}"
        # Each day has one three-row band per pair.
        slots = []
        r = start
        while r < sheet.nrows and normalize_pair_key(cell_text(sheet, r, 5)) in PAIR_TIMES:
            if r != start and cell_text(sheet, r, 4) in DAYS_RU:
                break
            slots.append(r)
            r += 3
        for row in range(start, r):
            for month, column in MONTH_COL_MAP.items():
                value = sheet.cell_value(row, column)
                if isinstance(value, float) and value.is_integer() and 1 <= value <= 31:
                    calendar[(year, month, int(value))] = week
        for group, (left, right) in groups.items():
            lessons = []
            for i, row in enumerate(slots):
                for col in range(6, right):
                    end = merges.get((row, col), col + 1)
                    title = cell_text(sheet, row, col)
                    if end <= left or not subject_title(title):
                        continue
                    lessons.extend(read_lesson(sheet, row, col, end, slots, i, left, right,
                                               col < left or end > right))
                    if title not in subjects[group]:
                        subjects[group].append(title)
            data[group].setdefault(week, {})[day] = lessons
    book.release_resources()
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
    return dict(groups=list(groups), calendar_weeks=calendar, data=data,
                group_subjects=subjects, subject_index=subject_index)


def resolve_week_key(parsed: dict, target_dt: datetime) -> str:
    return parsed["calendar_weeks"].get((target_dt.year, target_dt.month, target_dt.day), "")


def get_active_lessons_for_date(parsed: dict, group: str, target_dt: datetime, subgroup=None) -> list[dict]:
    week = resolve_week_key(parsed, target_dt)
    lessons = parsed["data"].get(group, {}).get(week, {}).get(DAYS_RU[target_dt.weekday()], [])
    return sorted((item for item in lessons if (not subgroup or item["subgroup"] in (None, subgroup))
                   and (not item["dates"] or (target_dt.day, target_dt.month) in item["dates"])),
                  key=lambda item: item["first"])


def format_pair_block(item):
    first, last = item["first"], item["last"]
    start = PAIR_TIMES[f"{first}-{first+1}"].split("-")[0].replace(".", ":")
    end = PAIR_TIMES[f"{last-1}-{last}"].split("-")[1].replace(".", ":")
    rooms, teachers = [], []
    for value in item["meta"]:
        if "зал" in value.casefold():
            rooms.append(value)
        elif re.search(r"\d", value):
            rooms.append("ауд. " + value)
        else:
            teachers.append(value)
    place = " · ".join(html.escape(room) for room in rooms)
    details = [item["kind"], *teachers]
    if item["subgroup"]:
        details.append(f"подгруппа {item['subgroup']}")
    return (f"<b>{html.escape(item['subject'])}</b>\n{start}–{end}"
            + (f" · <b>{place}</b>" if place else "")
            + "\n" + html.escape(" · ".join(details)))


def format_day_section_header(day_title, subtitle=None):
    header = f"<b>{html.escape(day_title.capitalize())}</b>"
    return header + ("\n" + html.escape(subtitle) if subtitle else "")


def format_day_text(parsed: dict, group: str, target_dt: datetime, label: str, subgroup=None) -> str:
    week_key = resolve_week_key(parsed, target_dt)
    pretty_date = format_ru_date_with_weekday(target_dt)

    lessons = get_active_lessons_for_date(parsed, group, target_dt, subgroup)
    header = format_day_section_header(
        pretty_date, "  ·  ".join(filter(None, (label, group, week_key)))
    )
    if not week_key:
        return f"{header}\n\n<i>На эту дату в файле нет расписания.</i>"
    if not lessons:
        return f"{header}\n\n<i>пар нет</i>"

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
        if not resolve_week_key(parsed, cur_dt):
            parts.append("<i>На эту дату в файле нет расписания.</i>")
        elif not lessons:
            parts.append("<i>пар нет</i>")
        else:
            for item in lessons:
                parts.append(format_pair_block(item))

    return "\n".join(parts).strip()


def format_exams_text(group: str) -> str:
    return (
        f"<b>Расписание экзаменов</b>\n"
        f"<i>Группа: {html.escape(group)}</i>\n"
        f"<i>Расписания экзаменов пока нет.</i>"
    )


def format_semwork_list_text(parsed: dict, group: str, rec: dict) -> str:
    subjects = parsed.get("group_subjects", {}).get(group, [])
    group_notes = (rec.get("sem_notes") or {}).get(group) or {}

    lines = [
        "<b>Семестровые работы (заметки)</b>",
        f"<i>Группа: {html.escape(group)}</i>",
    ]
    if not subjects:
        lines.append("Предметы не найдены.")
    else:
        for subj in subjects:
            notes = group_notes.get(subj) or []
            lines.append(f"• <b>{html.escape(subj)}</b>")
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


def groups_keyboard(groups: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text=g, callback_data=f"set_group:{g}")
            for g in groups[i : i + 2]
        ]
        for i in range(0, len(groups), 2)
    ]
    return InlineKeyboardMarkup(rows)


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
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(text="Назад в меню", callback_data="back_menu")]]
    )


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
        rows.append(
            [InlineKeyboardButton(text=short_label, callback_data=f"sem_subj:{h_key}")]
        )
    rows.append([InlineKeyboardButton(text="Назад", callback_data="works")])
    return InlineKeyboardMarkup(rows)


def semwork_subject_keyboard(h_key: str, has_notes: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    rows.append([InlineKeyboardButton("Добавить с дедлайном", callback_data=f"dated_note:{h_key}")])
    if has_notes:
        rows.append(
            [InlineKeyboardButton(text="Очистить заметки", callback_data=f"sem_clear:{h_key}")]
        )
    rows.append(
        [
            InlineKeyboardButton(text="К предметам", callback_data="menu_semwork"),
            InlineKeyboardButton(text="В меню", callback_data="back_menu"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def keyboard(*rows):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=action) for label, action in row]
        for row in rows
    ])


def main_menu_keyboard():
    return keyboard(
        [("Сегодня", "view:today"), ("Завтра", "view:tomorrow")],
        [("Расписание", "schedule"), ("Мои работы", "works")],
        [("Настройки", "settings")],
    )


def back_to(section):
    return keyboard([("Назад", section)])


def home_screen(parsed, rec, now):
    group = rec.get("group")
    if group not in parsed["groups"]:
        return "Выбери свою группу.", groups_keyboard(parsed["groups"])
    subgroup = rec.get("subgroup")
    header = f"<b>{html.escape(group)}</b> · " + (f"подгруппа {subgroup}" if subgroup else "обе подгруппы")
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
        parts = [f"Сейчас · до {end:%H:%M}\n{format_pair_block(item)}" for end, item in current]
    elif upcoming:
        start = upcoming[0][0]
        minutes = (int((start - now).total_seconds()) + 59) // 60
        prior = [item["last"] for item in lessons if lesson_bounds(now, item)[1] <= now]
        gap = prior and upcoming[0][1]["first"] > max(prior) + 1
        label = f"Окно до {start:%H:%M}" if gap else f"Следующая пара · через {minutes} мин"
        parts = [label] + [format_pair_block(item) for when, item in upcoming if when == start]
    else:
        parts = ["На сегодня всё." if lessons else "Сегодня занятий нет." if resolve_week_key(parsed, now)
                 else "На сегодня в файле нет расписания."]
        for y, m, d in sorted(parsed["calendar_weeks"]):
            day = datetime(y, m, d, tzinfo=TZ)
            if day.date() <= now.date():
                continue
            future = get_active_lessons_for_date(parsed, group, day, subgroup)
            if future:
                parts.append(f"Следующая пара · {day:%d.%m}")
                parts.extend(format_pair_block(item) for item in future if item["first"] == future[0]["first"])
                break
    return header + "\n\n" + "\n".join(parts), main_menu_keyboard()


def section_screen(section, parsed, rec, now):
    group = rec.get("group")
    if section == "back_menu" or group not in parsed["groups"]:
        return home_screen(parsed, rec, now)
    if section == "schedule":
        return "<b>Расписание</b> · " + html.escape(group), keyboard(
            [("Вся неделя", "view:week")],
            [("До конца дня", "remaining"), ("Следующая пара", "view:next")],
            [("Поиск по предмету", "search"), ("Изменения", "changes:0")],
            [("Экзамены", "view:exams")], [("Назад", "back_menu")])
    if section == "settings":
        subgroup = rec.get("subgroup") or "обе"
        return "<b>Настройки</b>", keyboard(
            [(f"Группа · {group}", "change_group"), (f"Подгруппа · {subgroup}", "subgroups")],
            [("Уведомления", "alerts"), ("Связь с админом", "menu_support")],
            [("Назад", "back_menu")])
    tasks = open_tasks(rec)
    lines = ["<b>Мои работы</b> · " + html.escape(group)]
    rows = []
    if tasks:
        due, subject, ident, body = tasks[0]
        day = datetime.fromisoformat(due)
        label = "Просрочено" if day.date() < now.date() else "Ближайший дедлайн"
        lines.extend([f"{label} · {day:%d.%m.%Y}", f"<b>{html.escape(subject)}</b>", html.escape(body)])
        rows.append([("✓ Сдано", "finish:" + ident)])
    else:
        lines.append("Открытых дедлайнов нет.")
    rows.extend([[("Все дедлайны", "tasks:0"), ("Заметки по предметам", "menu_semwork")], [("Назад", "back_menu")]])
    return "\n".join(lines), keyboard(*rows)



def alert_settings(rec):
    daily = rec.get("send_time") or "выкл."
    lead = rec.get("lead_minutes", 0)
    before = f"за {lead} мин" if lead else "выкл."
    deadlines = rec.get("deadline_time") or "выкл."
    return ("<b>Уведомления</b>\nВремя по Волгограду. Выбери, что настроить.",
            keyboard([(f"Расписание дня · {daily}", "menu_time")],
                     [(f"Перед парой · {before}", "lead_menu")],
                     [(f"За день до дедлайна · {deadlines}", "deadline_menu")],
                     [(("Изменения расписания · вкл." if rec.get("change_alerts") else "Изменения расписания · выкл."),
                       "updates:off" if rec.get("change_alerts") else "updates:on")],
                     [("Назад", "settings")]))


def remaining_today(parsed, group, now, subgroup):
    if not resolve_week_key(parsed, now):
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
    return f"<b>До конца дня · {now:%d.%m}</b>\n\n" + "\n\n".join(rows) + f"\n\nКонец занятий в <b>{latest_end:%H:%M}</b>."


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
                matches.append(f"<b>{day:%d.%m} · {DAYS_RU[day.weekday()].lower()}</b>\n" + format_pair_block(item))
                if len(matches) == 10:
                    break
        if len(matches) == 10:
            break
    if not matches:
        return "Предстоящих пар по этому запросу нет. Попробуй часть названия предмета."
    return "<b>Поиск по предмету · ближайшие занятия (до 10)</b>\n\n" + "\n\n".join(matches)


def open_tasks(rec):
    return sorted((n["due"], subject, n["id"], n["text"])
                   for subject, notes in rec.get("sem_notes", {}).get(rec["group"], {}).items()
                   for n in notes if isinstance(n, dict) and n.get("due") and not n.get("done"))


def personal_deadlines(rec, page):
    tasks = open_tasks(rec)
    size = 6
    page = max(0, min(page, (len(tasks) - 1) // size))
    lines = ["<b>Мои дедлайны</b> · " + html.escape(rec["group"])]
    rows = []
    for index, (due, subject, ident, body) in enumerate(tasks[page*size:(page+1)*size], page*size+1):
        day = datetime.fromisoformat(due)
        lines.append(f"<b>{index}. {day:%d.%m.%Y} · {html.escape(subject)}</b>\n{html.escape(body[:400])}")
        rows.append([(f"✓ Сдано · {index}", f"done:{ident}:{page}")])
    if not tasks:
        lines.append("Открытых дедлайнов нет. Добавить работу можно в разделе «Семестровые работы».")
    rows.extend(page_navigation("tasks", page, len(tasks), size))
    rows.append([("К предметам", "menu_semwork"), ("Назад", "works")])
    return "\n\n".join(lines), keyboard(*rows)


def page_navigation(prefix, page, total, size):
    buttons = []
    if page:
        buttons.append(("← Назад", f"{prefix}:{page-1}"))
    if (page+1)*size < total:
        buttons.append(("Дальше →", f"{prefix}:{page+1}"))
    return [buttons] if buttons else []


def schedule_snapshot(parsed):
    result = {}
    for group in parsed["groups"]:
        slots = {}
        for y, m, d in parsed["calendar_weeks"]:
            day = datetime(y, m, d, tzinfo=TZ)
            for item in get_active_lessons_for_date(parsed, group, day):
                key = f"{day:%Y-%m-%d}/{item['first']:02d}-{item['last']:02d}"
                slots.setdefault(key, []).append([item["subgroup"], item["subject"], item["kind"], item["meta"]])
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
    raw = file.read_bytes()
    parsed = parse_schedule(filepath, raw)
    if not parsed["groups"] or not parsed["calendar_weeks"] or not any(parsed["group_subjects"].values()):
        raise ValueError("В Excel нет групп, дат или занятий")
    parsed["revision"] = load_revision(parsed, hashlib.sha256(raw).hexdigest(), snapshot_path)
    return dict(parsed=parsed, excel_signature=(stat.st_mtime_ns, stat.st_size),
                loaded=datetime.now(TZ), excel_modified=datetime.fromtimestamp(stat.st_mtime, TZ))


def visible_changes(revision, group, subgroup, now):
    for key, (before, after) in revision.get("delta", {}).get(group, {}).items():
        day, hours = key.split("/")
        if day < now.date().isoformat():
            continue
        def visible(rows):
            return sorted(" · ".join([subject, kind, *meta] + ([f"подгр. {sg}"] if sg else []))
                          for sg, subject, kind, meta in rows if not subgroup or sg in (None, subgroup))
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
    page = max(0, min(page, (len(changes)-1)//size))
    lines = ["<b>Изменения расписания</b> · " + html.escape(rec["group"])]
    lines.extend(changes[page*size:(page+1)*size])
    if not changes:
        lines.append("Первая версия сохранена для сравнения." if revision.get("baseline")
                     else "В последнем обновлении для тебя нет изменений на сегодня и будущие даты.")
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
    start = PAIR_TIMES[f"{first}-{first+1}"].split("-")[0]
    end = PAIR_TIMES[f"{last-1}-{last}"].split("-")[1]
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
        return f'{note["text"]} · до {due}' + (" · ✓ сдано" if note.get("done") else "")
    return str(note)


def broadcast_file():
    return Path(USERS_FILE).with_name("broadcast_state.json")


def read_broadcast():
    path = broadcast_file()
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else {}


def save_broadcast(state):
    path = broadcast_file()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf8")
    os.replace(tmp, path)


def owner_id():
    pinned = load_users().get("_owner_id")
    return str(pinned) if pinned else os.getenv("ADMIN_USER_ID", "").strip()


async def claimadmin_cmd(update, context):
    user = update.effective_user
    message = update.effective_message
    if update.effective_chat.type != "private":
        await message.reply_text("Открой личный чат с ботом и отправь /claimadmin.")
        return
    users = load_users()
    pinned = users.get("_owner_id")
    if pinned:
        text = ("Доступ уже привязан к твоему аккаунту. Проверь /status."
                if str(pinned) == str(user.id) else "Доступ владельца уже привязан.")
    elif (user.username or "").casefold() != "vipkaza_x":
        text = "Этот аккаунт не может подтвердить доступ владельца."
    else:
        users["_owner_id"] = str(user.id)
        save_users(users)
        text = "Готово. Ты администратор. Доступны /users, /status и /broadcast."
    await message.reply_text(text)


async def myid_cmd(update, context):
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text("Напиши /myid в личном чате с ботом.")
        return
    await update.effective_message.reply_text(f"Твой Telegram ID: {update.effective_user.id}")


def private_owner(update):
    return (str(update.effective_user.id) == owner_id()
            and update.effective_chat.type == "private")


async def broadcast_cmd(update, context):
    message = update.effective_message
    if not private_owner(update):
        await message.reply_text("Команда доступна владельцу в личном чате с ботом. Узнать свой Telegram ID: /myid.")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.reply_text("Напиши /broadcast и текст объявления в одном сообщении.")
        return
    previous = read_broadcast()
    if previous.get("status") == "sending" and previous.get("owner") == update.effective_user.id:
        await message.reply_text("Предыдущая рассылка ещё идёт. Я пришлю результат.")
        return
    ids = sorted({int(uid) for uid, rec in load_users().items()
                  if uid.isdecimal() and isinstance(rec, dict) and str(rec.get("chat_id")) == uid})
    if not ids:
        await message.reply_text("Пока нет сохранённых личных чатов.")
        return
    ident = uuid4().hex
    heading = "📢 Объявление"
    body = parts[1]
    if len(heading) + 2 + len(body) > 4096:
        await message.reply_text("Сократи текст: объявление с заголовком должно помещаться в 4096 символов.")
        return
    announcement = f"<b>{heading}</b>\n\n<blockquote>{html.escape(body)}</blockquote>"
    state = dict(status="draft", id=ident, text=announcement, parse_mode="HTML", ids=ids, owner=update.effective_user.id,
                 cursor=0, sent=0, failed=0)
    await message.reply_text(state["text"], parse_mode=state["parse_mode"])
    save_broadcast(state)
    await message.reply_text(f"Предпросмотр выше. Отправить в личные чаты: {len(ids)}?",
                             reply_markup=keyboard([("Отправить всем", "cast:send:"+ident),
                                                    ("Отмена", "cast:cancel:"+ident)]))


async def broadcast_button(update, context):
    query = update.callback_query
    state = read_broadcast()
    _, action, ident = query.data.split(":")
    if not private_owner(update) or state.get("owner") != update.effective_user.id:
        await query.answer("Только для владельца.")
        return
    if state.get("status") != "draft" or ident != state.get("id"):
        await query.answer("Этот предпросмотр уже закрыт.")
        return
    send = action == "send"
    state["status"] = "sending" if send else "cancelled"
    save_broadcast(state if send else {})
    await query.answer()
    await query.edit_message_text("Отправка началась." if send else "Рассылка отменена.")


async def broadcast_tick(context):
    state = read_broadcast()
    if state.get("status") != "sending" or str(state.get("owner")) != owner_id():
        return
    if state.get("resume_at", 0) > datetime.now(TZ).timestamp():
        return
    for _ in range(10):
        index = state["cursor"]
        if index == len(state["ids"]):
            unknown = index - state["sent"] - state["failed"]
            report = (f"Рассылка завершена. Отправлено: {state['sent']}. "
                      f"Ошибок: {state['failed']}. Без подтверждения: {unknown}.")
            await context.bot.send_message(chat_id=state["owner"], text=report)
            save_broadcast({})
            return
        # Reserve before sending: an interrupted request must not be replayed blindly.
        state["cursor"] = index + 1
        save_broadcast(state)
        try:
            await context.bot.send_message(chat_id=state["ids"][index], text=state["text"], parse_mode=state.get("parse_mode"))
        except RetryAfter as exc:
            delay = exc.retry_after
            seconds = delay.total_seconds() if isinstance(delay, timedelta) else delay
            state.update(cursor=index, resume_at=datetime.now(TZ).timestamp() + seconds + 1)
            save_broadcast(state)
            return
        except (BadRequest, Forbidden):
            state["failed"] += 1
        except NetworkError:
            pass  # Telegram may have accepted the message before the connection failed.
        else:
            state["sent"] += 1
        save_broadcast(state)
        await asyncio.sleep(0.1)



async def status_cmd(update, context):
    owner = owner_id()
    if str(update.effective_user.id) != owner:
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
            if not any(msg in reason for msg in ("message to edit not found", "message can't be edited",
                                                 "message can not be edited")):
                raise
    msg = await bot.send_message(**kwargs)
    return msg.message_id


async def send_long_message(bot, chat_id, text, reply_markup=None, users=None, uid=None, rec=None):
    pages = message_pages(text)
    if rec is None:
        ids = []
        for i, page in enumerate(pages):
            msg = await bot.send_message(chat_id=chat_id, text=page, parse_mode="HTML",
                                         reply_markup=reply_markup if i == len(pages)-1 else None)
            ids.append(msg.message_id)
        return ids
    mid = await show_page(bot, chat_id, rec, pages, reply_markup, 0)
    if len(pages) > 1:
        rec["screen_pages"] = {"pages": pages, "markup": reply_markup.to_dict() if reply_markup else None}
    else:
        rec.pop("screen_pages", None)
    rec["last_bot_message_ids"] = [mid]
    users[uid] = rec
    save_users(users)
    return [mid]



async def start_cmd(update, context):
    await menu_cmd(update, context)


async def menu_cmd(update, context):
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    rec.update(awaiting_time=False, awaiting_sem_note=None)
    rec.pop("input_mode", None)
    if update.message:
        await delete_message_safe(context.bot, chat_id, update.message.message_id)
    text, kb = home_screen(context.bot_data["parsed"], rec, datetime.now(TZ))
    await send_long_message(context.bot, chat_id, text, kb, users, uid, rec)


async def text_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    txt = " ".join(update.message.text.split()).strip()
    if not txt:
        return
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    parsed = context.bot_data["parsed"]

    await delete_message_safe(context.bot, chat_id, update.message.message_id)

    mode = rec.get("input_mode")
    if mode == "search" and rec.get("group"):
        answer = subject_search(parsed, rec["group"], rec.get("subgroup"), txt, datetime.now(TZ))
        await send_long_message(context.bot, chat_id, answer,
                                reply_markup=back_to("schedule"),
                                users=users, uid=uid, rec=rec)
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
        await send_long_message(context.bot, chat_id, text, reply_markup=kb,
                                users=users, uid=uid, rec=rec)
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
                    await send_long_message(context.bot, chat_id, "Введи сегодняшнюю или будущую дату и текст заметки.",
                                            reply_markup=back_only_keyboard(), users=users, uid=uid, rec=rec)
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
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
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
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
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
    text = format_day_text(context.bot_data["parsed"], group, datetime.now(TZ), "Сегодня", rec.get("subgroup"))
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

    users = load_users()
    rec = get_user_record(users, uid, chat_id)

    if data.startswith("screen:"):
        state = rec.get("screen_pages")
        if state and clicked_msg_id in rec.get("last_bot_message_ids", []):
            page = int(data.split(":")[1])
            if 0 <= page < len(state["pages"]):
                kb = InlineKeyboardMarkup.de_json(state["markup"], context.bot) if state["markup"] else None
                mid = await show_page(context.bot, chat_id, rec, state["pages"], kb, page)
                rec["last_bot_message_ids"] = [mid]
                users[uid] = rec
                save_users(users)
        return
    if data == "open_home":
        rec["last_bot_message_ids"] = []
        data = "back_menu"

    rec.pop("input_mode", None)
    rec["awaiting_time"] = False
    rec["awaiting_sem_note"] = None
    if data in {"remaining", "search", "updates:on", "updates:off"} or data.startswith(("tasks:", "changes:", "done:", "finish:")):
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

    if data in {"alerts", "lead_menu", "deadline_menu", "subgroups", "view:next", "view:date"} or data.startswith(("lead:", "subgroup:", "deadline:", "dated_note:")):
        group = rec.get("group")
        text, kb = alert_settings(rec)
        if data == "lead_menu":
            text = "<b>Напоминание перед парой</b>\nЗа сколько минут прислать предмет и аудиторию?"
            kb = keyboard([("За 5 мин", "lead:5"), ("За 10 мин", "lead:10"), ("За 15 мин", "lead:15")],
                          [("Выключить перед парами", "lead:0")], [("Назад", "alerts")])
        elif data.startswith("lead:"):
            value = data.split(":")[1]
            if value in {"0", "5", "10", "15"}:
                rec["lead_minutes"] = int(value)
            text, kb = alert_settings(rec)
        elif data == "deadline_menu":
            rec["input_mode"] = "deadline_time"
            text = ("<b>Дедлайны</b>\nНапиши время напоминания за день до срока "
                    "по Волгограду, например 18:00.")
            kb = keyboard([("Выключить напоминания о дедлайнах", "deadline:off")], [("Назад", "alerts")])
        elif data == "deadline:off":
            rec["deadline_time"] = None
            text, kb = alert_settings(rec)
        elif not group and data != "alerts":
            text, kb = "Сначала выбери группу.", groups_keyboard(parsed["groups"])
        elif data == "subgroups":
            selected = rec.get("subgroup") or "обе"
            text = f"<b>{html.escape(group)} · подгруппа</b>\nСейчас выбрано: {selected}. Общие пары видны всем."
            kb = keyboard([("Первая", "subgroup:1"), ("Вторая", "subgroup:2")],
                          [("Обе подгруппы", "subgroup:0")], [("Назад", "settings")])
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
            text = ("<b>Заметка с дедлайном</b>\nПришли дату и текст одним сообщением, "
                    "например <i>18.12.2026 Сдать отчёт</i>.\n"
                    "Напоминания включаются отдельно в разделе «Уведомления».")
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
    if data == "view:today":
        text = format_day_text(parsed, group, now, "Сегодня", rec.get("subgroup"))
        kb = back_to("back_menu")
    elif data == "view:tomorrow":
        text = format_day_text(parsed, group, now + timedelta(days=1), "Завтра", rec.get("subgroup"))
        kb = back_to("back_menu")
    elif data == "view:week":
        text = format_week_text(parsed, group, now, rec.get("subgroup"))
        kb = back_to("schedule")
    elif data == "view:exams":
        text = format_exams_text(group)
        kb = back_to("schedule")
    else:
        users[uid] = rec
        save_users(users)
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
            yield ("revision-" + revision["id"], "<b>Обновилось расписание</b>\n\n"
                   + "\n\n".join(changes[:2])
                   + "\n\nВсе изменения — в разделе «Изменения расписания».")
    if group not in parsed["groups"]:
        return
    if not any(rec.get(key) for key in ("send_time", "lead_minutes", "deadline_time")):
        return
    lessons = get_active_lessons_for_date(parsed, group, now, subgroup)
    daily = parse_time_str(rec.get("send_time"))
    if daily and resolve_week_key(parsed, now) and (now.weekday() < 5 or lessons):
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
                    yield ("due-" + note["id"], "<b>Завтра дедлайн</b>\n"
                           + html.escape(subject) + "\n" + html.escape(note_label(note)))


# Handlers and a dispatch for one recipient must not overwrite each other's JSON snapshot.
state_lock = asyncio.Lock()


def record_activity(update):
    user = update.effective_user
    if not user or user.is_bot:
        return
    users = load_users()
    rec = users.setdefault(str(user.id), {})
    if not isinstance(rec, dict):
        return
    rec.update(last_seen=int(datetime.now(TZ).timestamp()),
               display_name=user.full_name, username=user.username)
    save_users(users)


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
    if groups:
        lines.extend(["", "<b>По группам</b>", " · ".join(
            f"{html.escape(name)}: {count}" for name, count in sorted(groups.items()))])
    size = 10
    last_page = max(0, (len(members) - 1) // size)
    page = min(max(0, page), last_page)
    lines.extend(["", f"<b>Список · {page + 1}/{last_page + 1}</b>"])
    for uid, rec in members[page*size:(page+1)*size]:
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
    text, markup = user_report(load_users(), datetime.now(TZ), page)
    if query:
        await query.answer()
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
        except BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise
    else:
        await update.effective_message.reply_text(text, parse_mode="HTML", reply_markup=markup)



def serialized(handler):
    @wraps(handler)
    async def wrapped(update, context):
        async with state_lock:
            record_activity(update)
            return await handler(update, context)
    return wrapped


async def minute_dispatch_job(context):
    info = context.bot_data
    if "excel_signature" in info:
        try:
            stat = Path(EXCEL_FILE).stat()
            if (stat.st_mtime_ns, stat.st_size) != info["excel_signature"]:
                info.update(load_schedule_version(EXCEL_FILE, Path(USERS_FILE).with_name("schedule_history.json")))
        except Exception as exc:
            print(f"Не удалось обновить Excel: {type(exc).__name__}: {exc}", flush=True)
    parsed = context.bot_data["parsed"]
    # Take a fresh snapshot per recipient, allowing settings changes between recipients.
    snapshot = load_users()
    tick = datetime.now(TZ)
    for uid, info in snapshot.items():
        if not isinstance(info, dict) or not info.get("chat_id"):
            continue
        ledger = info.get("sent_notifications", {})
        sent_today = ledger.get("keys", []) if ledger.get("date") == tick.date().isoformat() else []
        if not any(key not in sent_today for key, _ in due_notifications(parsed, info, tick)):
            continue
        async with state_lock:
            users = load_users()
            rec = users.get(uid)
            if not isinstance(rec, dict) or not rec.get("chat_id"):
                continue
            now = datetime.now(TZ)
            today = now.date().isoformat()
            sent = rec.get("sent_notifications", {})
            if sent.get("date") != today:
                sent = {"date": today, "keys": []}
            for key, text in due_notifications(parsed, rec, now):
                if key in sent["keys"]:
                    continue
                try:
                    await send_long_message(context.bot, rec["chat_id"], text,
                                            reply_markup=keyboard([("Открыть меню", "open_home")]))
                except TelegramError as exc:
                    print(f"Ошибка рассылки: {type(exc).__name__}", flush=True)
                    break
                if key.startswith("revision-"):
                    rec["seen_revision"] = parsed["revision"]["id"]
                sent["keys"].append(key)
                rec["sent_notifications"] = sent
                save_users(users)
    context.bot_data["last_dispatch"] = datetime.now(TZ)



def main() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    app = Application.builder().token(BOT_TOKEN).build()
    app.bot_data.update(load_schedule_version(EXCEL_FILE, Path(USERS_FILE).with_name("schedule_history.json")))
    parsed = app.bot_data["parsed"]
    app.bot_data["version"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:10]

    app.add_handler(CommandHandler("start", serialized(start_cmd)))
    app.add_handler(CommandHandler("menu", serialized(menu_cmd)))
    app.add_handler(CommandHandler("group", serialized(group_cmd)))
    app.add_handler(CommandHandler("today", serialized(today_cmd)))
    app.add_handler(CommandHandler("broadcast", serialized(broadcast_cmd)))
    app.add_handler(CallbackQueryHandler(serialized(broadcast_button), pattern=r"^cast:(send|cancel):[0-9a-f]{32}$"))
    app.add_handler(CommandHandler("claimadmin", serialized(claimadmin_cmd)))
    app.add_handler(CommandHandler("myid", serialized(myid_cmd)))
    app.add_handler(CommandHandler("users", serialized(users_report)))
    app.add_handler(CallbackQueryHandler(serialized(users_report), pattern=r"^adminusers:[0-9]+$"))
    app.add_handler(CommandHandler("status", serialized(status_cmd)))
    app.add_handler(CallbackQueryHandler(serialized(callback_handler)))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, serialized(text_menu_handler)))

    app.job_queue.run_repeating(broadcast_tick, interval=3, first=2, name="owner_broadcast",
                                job_kwargs={"max_instances": 1, "coalesce": True})
    app.job_queue.run_repeating(
        minute_dispatch_job, interval=20, first=1, name="minute_schedule_dispatch",
        job_kwargs={"coalesce": True, "max_instances": 1, "misfire_grace_time": 60}
    )
    print(f"Запущено. Группы: {', '.join(parsed['groups'])}")
    app.run_polling()


if __name__ == "__main__":
    main()
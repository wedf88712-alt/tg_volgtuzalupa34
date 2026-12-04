import asyncio
import hashlib
import html
import json
import os
import re
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo

import xlrd
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
EXCEL_FILE = "ОН_ФТКМ_3 курс(3).xls"
USERS_FILE = "users.json"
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
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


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


async def clear_previous_bot_messages(
    bot, chat_id: int, users: dict, uid: str, rec: dict
) -> None:
    msg_ids = rec.get("last_bot_message_ids") or []
    for mid in msg_ids:
        await delete_message_safe(bot, chat_id, mid)
    rec["last_bot_message_ids"] = []
    users[uid] = rec
    save_users(users)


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
    kind = "Лекция"
    kind = "Практика"
    if shared:
        kind = "Практика"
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
                kind = "Лекция" if v.lower() == "лек." else "Семинар"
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


def parse_schedule(filepath: str) -> dict:
    book = xlrd.open_workbook(filepath, formatting_info=True)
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
    subject_index = {g: {hashlib.md5(f"{g}::{s}".encode()).hexdigest()[:10]: s
                         for s in names} for g, names in subjects.items()}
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


def get_active_lessons_for_date(parsed: dict, group: str, target_dt: datetime) -> list[dict]:
    week = resolve_week_key(parsed, target_dt)
    lessons = parsed["data"].get(group, {}).get(week, {}).get(DAYS_RU[target_dt.weekday()], [])
    return sorted((item for item in lessons if not item["dates"]
                   or (target_dt.day, target_dt.month) in item["dates"]),
                  key=lambda item: item["first"])


def format_pair_block(item: dict) -> str:
    first, last = item["first"], item["last"]
    start = PAIR_TIMES[f"{first}-{first+1}"].split("-")[0]
    end = PAIR_TIMES[f"{last-1}-{last}"].split("-")[1]
    kind = item["kind"]
    if item["subgroup"]:
        kind += f" · подгруппа {item['subgroup']}"
    lines = [f"› <b>{start}–{end} · {first}–{last} часы</b>",
             f"  <b>{html.escape(item['subject'])}</b>", f"  {kind}"]
    if item["meta"]:
        lines.append("  <i>" + html.escape(" · ".join(item["meta"])) + "</i>")
    return "\n".join(lines)


def format_day_section_header(day_title: str, subtitle: str | None = None) -> str:
    if subtitle:
        return (
            f"<b>{html.escape(day_title)}</b>\n"
            f"<i>{html.escape(subtitle)}</i>\n"
            f"┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"
        )
    return f"<b>{html.escape(day_title)}</b>\n┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄"


def format_day_text(parsed: dict, group: str, target_dt: datetime, label: str) -> str:
    week_key = resolve_week_key(parsed, target_dt)
    pretty_date = format_ru_date_with_weekday(target_dt)

    lessons = get_active_lessons_for_date(parsed, group, target_dt)
    header = format_day_section_header(
        pretty_date, "  ·  ".join(filter(None, (label, group, week_key)))
    )
    if not week_key:
        return f"{header}\n\n◦ <i>На эту дату в файле нет расписания.</i>"
    if not lessons:
        return f"{header}\n\n◦ <i>пар нет</i>"

    cards = [format_pair_block(item) for item in lessons]
    return header + "\n\n" + "\n\n".join(cards)


def format_week_text(parsed: dict, group: str, target_dt: datetime) -> str:
    monday_dt = target_dt - timedelta(days=target_dt.weekday())

    parts = [f"<b>{html.escape(group)} · Неделя с {monday_dt:%d.%m.%Y}</b>"]

    for day_offset in range(6):
        cur_dt = monday_dt + timedelta(days=day_offset)
        day_heading = format_ru_date_with_weekday(cur_dt)
        lessons = get_active_lessons_for_date(parsed, group, cur_dt)

        parts.append("\n" + format_day_section_header(day_heading))
        if not resolve_week_key(parsed, cur_dt):
            parts.append("◦ <i>На эту дату в файле нет расписания.</i>")
        elif not lessons:
            parts.append("◦ <i>пар нет</i>")
        else:
            for item in lessons:
                parts.append(format_pair_block(item))

    return "\n".join(parts).strip()


def format_exams_text(group: str) -> str:
    return (
        f"<b>Расписание экзаменов</b>\n"
        f"<i>Группа: {html.escape(group)}</i>\n"
        f"┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄\n\n"
        f"✦ <i>Расписания экзаменов пока нет.</i>"
    )


def format_semwork_list_text(parsed: dict, group: str, rec: dict) -> str:
    subjects = parsed.get("group_subjects", {}).get(group, [])
    group_notes = (rec.get("sem_notes") or {}).get(group) or {}

    lines = [
        "<b>Семестровые работы (заметки)</b>",
        f"<i>Группа: {html.escape(group)}</i>",
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄",
    ]
    if not subjects:
        lines.append("Предметы не найдены.")
    else:
        for subj in subjects:
            notes = group_notes.get(subj) or []
            lines.append(f"• <b>{html.escape(subj)}</b>")
            for n_item in notes:
                lines.append(f"   — {html.escape(str(n_item))}")

    lines.append("\nВыбери предмет для заметок:")
    return "\n".join(lines)


def format_semwork_subject_text(group: str, subj: str, notes: list[str]) -> str:
    lines = [
        f"<b>{html.escape(subj)}</b>",
        f"<i>Группа: {html.escape(group)}</i>",
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄",
    ]
    if notes:
        for idx, n_txt in enumerate(notes, start=1):
            lines.append(f"{idx}. {html.escape(str(n_txt))}")
    else:
        lines.append("Заметок пока нет.")
    lines.append("\nНапиши текст заметки следующим сообщением:")
    return "\n".join(lines)


def format_support_text() -> str:
    return (
        "<b>Связь с админом</b>\n"
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄\n"
        "<i>По всем вопросам и предложениям можете обращаться ко мне</i>\n\n"
        f"Контакт: <b>@{html.escape(ADMIN_USERNAME)}</b>"
    )


def format_time_prompt_text(cur_t: str | None) -> str:
    t_label = cur_t or "выключена"
    return (
        "<b>Настройка рассылки</b>\n"
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄\n"
        f"Текущее время: <b>{html.escape(t_label)}</b>\n"
        "<i>Приходит в выбранный час за текущий день — в день отправки</i>\n\n"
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
                InlineKeyboardButton(text="Отключить", callback_data="set_time:off"),
                InlineKeyboardButton(text="Назад", callback_data="back_menu"),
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
    subj_map = parsed.get("subject_index", {}).get(group, {})
    subjects = parsed["group_subjects"].get(group, [])
    rows: list[list[InlineKeyboardButton]] = []
    for h_key, subj_name in subj_map.items():
    for subj_name in subjects:
        h_key = subject_key(group, subj_name)
        short_label = subj_name if len(subj_name) <= 34 else subj_name[:31] + "..."
        rows.append(
            [InlineKeyboardButton(text=short_label, callback_data=f"sem_subj:{h_key}")]
        )
    rows.append([InlineKeyboardButton(text="Назад в меню", callback_data="back_menu")])
    return InlineKeyboardMarkup(rows)


def semwork_subject_keyboard(h_key: str, has_notes: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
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


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(text="Сегодня", callback_data="view:today"),
                InlineKeyboardButton(text="Завтра", callback_data="view:tomorrow"),
            ],
            [
                InlineKeyboardButton(text="Вся неделя", callback_data="view:week"),
                InlineKeyboardButton(text="Экзамены", callback_data="view:exams"),
            ],
            [
                InlineKeyboardButton(text="Семестровые работы", callback_data="menu_semwork"),
                InlineKeyboardButton(text="Время рассылки", callback_data="menu_time"),
            ],
            [
                InlineKeyboardButton(text="Сменить группу", callback_data="change_group"),
                InlineKeyboardButton(text="Связь с админом", callback_data="menu_support"),
            ],
        ]
    )


async def send_long_message(
    bot,
    chat_id: int,
    text: str,
    reply_markup=None,
    users: dict | None = None,
    uid: str | None = None,
    rec: dict | None = None,
    replace_previous: bool = False,
) -> list[int]:
    if replace_previous and users is not None and uid is not None and rec is not None:
        await clear_previous_bot_messages(bot, chat_id, users, uid, rec)

    max_len = 4000
    if len(text) <= max_len:
        msg = await bot.send_message(
            chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=reply_markup
        )
        sent_ids = [msg.message_id]
    else:
        chunks, current = [], ""
        for line in text.split("\n"):
            if len(current) + len(line) + 1 > max_len:
                chunks.append(current)
                current = line
            else:
                current = f"{current}\n{line}" if current else line
        if current:
            chunks.append(current)

        sent_ids = []
        for idx, chunk in enumerate(chunks):
            markup = reply_markup if idx == len(chunks) - 1 else None
            msg = await bot.send_message(
                chat_id=chat_id, text=chunk, parse_mode="HTML", reply_markup=markup
            )
            sent_ids.append(msg.message_id)

    if users is not None and uid is not None and rec is not None:
        rec["last_bot_message_ids"] = sent_ids
        users[uid] = rec
        save_users(users)

    return sent_ids


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    parsed = context.bot_data["parsed"]
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    rec["awaiting_time"] = False
    rec["awaiting_sem_note"] = None

    if update.message:
        await delete_message_safe(context.bot, chat_id, update.message.message_id)

    await send_long_message(
        context.bot,
        chat_id,
        f"Рассылка по умолчанию: <b>{html.escape(rec['send_time'])}</b>\n\nВыбери группу:",
        f"Рассылка по умолчанию: <b>{html.escape(rec.get('send_time') or 'выключена')}</b>\n\nВыбери группу:",
        reply_markup=groups_keyboard(parsed["groups"]),
        users=users,
        uid=uid,
        rec=rec,
        replace_previous=True,
    )


async def menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    rec["awaiting_time"] = False
    rec["awaiting_sem_note"] = None

    if update.message:
        await delete_message_safe(context.bot, chat_id, update.message.message_id)

    group = rec.get("group")
    if not group:
        parsed = context.bot_data["parsed"]
        await send_long_message(
            context.bot,
            chat_id,
            f"Рассылка по умолчанию: <b>{html.escape(rec['send_time'])}</b>\n\nВыбери группу:",
            f"Рассылка по умолчанию: <b>{html.escape(rec.get('send_time') or 'выключена')}</b>\n\nВыбери группу:",
            reply_markup=groups_keyboard(parsed["groups"]),
            users=users,
            uid=uid,
            rec=rec,
            replace_previous=True,
        )
        return

    t_label = rec.get("send_time") or "выключена"
    await send_long_message(
        context.bot,
        chat_id,
        f"<b>{html.escape(group)}</b>  ·  <b>{html.escape(t_label)}</b>",
        reply_markup=main_menu_keyboard(),
        users=users,
        uid=uid,
        rec=rec,
        replace_previous=True,
    )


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

    sem_ctx = rec.get("awaiting_sem_note")
    if isinstance(sem_ctx, dict):
        sem_group = sem_ctx.get("group") or rec.get("group")
        h_key = sem_ctx.get("h_key")
        subj_name = parsed.get("subject_index", {}).get(sem_group, {}).get(h_key)
        if sem_group and subj_name:
            sem_notes = rec.setdefault("sem_notes", {})
            g_notes = sem_notes.setdefault(sem_group, {})
            s_notes = g_notes.setdefault(subj_name, [])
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
                replace_previous=True,
            )
            return

    parsed_t = parse_time_str(txt)
    if rec.get("awaiting_time") or parsed_t is not None:
        if parsed_t is not None:
            formatted_t = format_time_str(parsed_t)
            rec["send_time"] = formatted_t
            rec["awaiting_time"] = False
            await send_long_message(
                context.bot,
                chat_id,
                f"Сохранено: <b>{formatted_t}</b>\n<i>Приходит в это время за текущий день</i>",
                reply_markup=main_menu_keyboard(),
                users=users,
                uid=uid,
                rec=rec,
                replace_previous=True,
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
                replace_previous=True,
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
            replace_previous=True,
        )
        return

    t_label = rec.get("send_time") or "выключена"
    await send_long_message(
        context.bot,
        chat_id,
        f"<b>{html.escape(group)}</b>  ·  <b>{html.escape(t_label)}</b>",
        reply_markup=main_menu_keyboard(),
        users=users,
        uid=uid,
        rec=rec,
        replace_previous=True,
    )


async def group_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    parsed = context.bot_data["parsed"]
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    rec["awaiting_time"] = False
    rec["awaiting_sem_note"] = None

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
        replace_previous=True,
    )


async def today_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    users = load_users()
    uid = str(update.effective_user.id)
    chat_id = update.effective_chat.id
    rec = get_user_record(users, uid, chat_id)
    rec["awaiting_sem_note"] = None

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
            replace_previous=True,
        )
        return
    text = format_day_text(context.bot_data["parsed"], group, datetime.now(TZ), "Сегодня")
    await send_long_message(
        context.bot,
        chat_id,
        text,
        reply_markup=main_menu_keyboard(),
        users=users,
        uid=uid,
        rec=rec,
        replace_previous=True,
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    parsed = context.bot_data["parsed"]
    uid = str(query.from_user.id)
    chat_id = query.message.chat_id
    clicked_msg_id = query.message.message_id
    data = query.data

    users = load_users()
    rec = get_user_record(users, uid, chat_id)

    old_ids = list(rec.get("last_bot_message_ids") or [])
    if clicked_msg_id not in old_ids:
        old_ids.append(clicked_msg_id)
    for mid in old_ids:
        await delete_message_safe(context.bot, chat_id, mid)
    rec["last_bot_message_ids"] = []

    if data == "back_menu":
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        group = rec.get("group") or "не выбрана"
        t_label = rec.get("send_time") or "выключена"
        await send_long_message(
            context.bot,
            chat_id,
            f"<b>{html.escape(group)}</b>  ·  <b>{html.escape(t_label)}</b>",
            reply_markup=main_menu_keyboard(),
            users=users,
            uid=uid,
            rec=rec,
            replace_previous=False,
        )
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
            replace_previous=False,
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
            replace_previous=False,
        )
        return

    if data == "set_time:off":
        rec["send_time"] = None
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        await send_long_message(
            context.bot,
            chat_id,
            "Рассылка отключена.",
            reply_markup=main_menu_keyboard(),
            users=users,
            uid=uid,
            rec=rec,
            replace_previous=False,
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
            replace_previous=False,
        )
        return

    if data.startswith("set_group:"):
        group = data.split(":", 1)[1]
        rec["group"] = group
        rec["awaiting_time"] = False
        rec["awaiting_sem_note"] = None
        today_text = format_day_text(parsed, group, datetime.now(TZ), "Сегодня")
        await send_long_message(
            context.bot,
            chat_id,
            today_text,
            reply_markup=main_menu_keyboard(),
            users=users,
            uid=uid,
            rec=rec,
            replace_previous=False,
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
            replace_previous=False,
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
            replace_previous=False,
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
                replace_previous=False,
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
            replace_previous=False,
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
            replace_previous=False,
        )
        return

    rec["awaiting_sem_note"] = None
    now = datetime.now(TZ)
    if data == "view:today":
        text = format_day_text(parsed, group, now, "Сегодня")
        kb = main_menu_keyboard()
    elif data == "view:tomorrow":
        text = format_day_text(parsed, group, now + timedelta(days=1), "Завтра")
        kb = main_menu_keyboard()
    elif data == "view:week":
        text = format_week_text(parsed, group, now)
        kb = main_menu_keyboard()
    elif data == "view:exams":
        text = format_exams_text(group)
        kb = back_only_keyboard()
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
        replace_previous=False,
    )


async def minute_dispatch_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    users = load_users()
    parsed = context.bot_data["parsed"]
    now = datetime.now(TZ)
    now_hhmm = format_time_str(now.time())
    is_weekend = now.weekday() in (5, 6)

    for uid, info in list(users.items()):
        if not isinstance(info, dict):
            continue
        chat_id = info.get("chat_id")
        group = info.get("group")
        target_hhmm = info.get("send_time")
        if not (chat_id and group and target_hhmm == now_hhmm):
            continue

        lessons = get_active_lessons_for_date(parsed, group, now)
        if not resolve_week_key(parsed, now) or (is_weekend and not lessons):
            continue

        rec = get_user_record(users, uid, int(chat_id))
        text = format_day_text(parsed, group, now, "Сегодня")
        try:
            await send_long_message(
                context.bot,
                int(chat_id),
                text,
                reply_markup=main_menu_keyboard(),
                users=users,
                uid=uid,
                rec=rec,
                replace_previous=True,
            )
        except Exception as e:
            print(f"Ошибка отправки {uid}: {e}")


def main() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    parsed = parse_schedule(EXCEL_FILE)
    app = Application.builder().token(BOT_TOKEN).build()
    app.bot_data["parsed"] = parsed

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("menu", menu_cmd))
    app.add_handler(CommandHandler("group", group_cmd))
    app.add_handler(CommandHandler("today", today_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_menu_handler))

    first_run = datetime.now(TZ).replace(second=5, microsecond=0) + timedelta(minutes=1)
    app.job_queue.run_repeating(
        minute_dispatch_job, interval=60, first=first_run, name="minute_schedule_dispatch"
    )
    print(f"Запущено. Группы: {', '.join(parsed['groups'])}")
    app.run_polling()


if __name__ == "__main__":
    main()
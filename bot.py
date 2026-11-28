import asyncio
import hashlib
import html
import json
import os
import re
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo

import pandas as pd
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = "9095841590:AAGdYCUgCpNDIdWkHoeOt3tr6OwU5Oq517w"
EXCEL_FILE = "ОН_ФТКМ_3 курс(5).xls"
USERS_FILE = "users.json"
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


def _clean_text(val: object) -> str:
    if val is None:
        return ""
    s = " ".join(str(val).split()).strip()
    if not s or s in {".", ",", ";", ":", "-", "–", "—", "nan", "NaN", "None"}:
        return ""
    return s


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
    return _clean_text(raw_label)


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


def format_dates_label(dates: list[tuple[int, int]]) -> str:
    if not dates:
        return ""
    formatted = [f"{d:02d}.{m:02d}" for d, m in dates]
    return ", ".join(formatted)


def strip_explicit_dates(text: str) -> str:
    cleaned = DATE_RANGE_RE.sub(" ", text)
    cleaned = re.sub(
        r"(?:^|[\s,;—·/()-]+)(?:с\s*)?\d{1,2}[./]\d{1,2}\.?(?:\s*(?:,|и|по|-|–|—)\s*(?:с\s*)?\d{1,2}[./]\d{1,2}\.?)+",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"(?:^|[\s,;—·/()-]+)(?:с\s*)?\d{1,2}[./]\d{1,2}\.?(?=$|[\s,;—·/()-]+)",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    return _clean_text(cleaned.strip(" ,;—·/-."))


def is_room_token(token: str) -> bool:
    t = _clean_text(token)
    if not t:
        return False
    low = t.lower()
    if low in {"008", "008а", "220а", "219", "1пп", "2 пп", "1 пп", "2пп"}:
        return True
    if low.startswith("зал") or "спортивный зал" in low or low.startswith("ауд"):
        return True
    if re.fullmatch(r"[А-ЯЁA-Z]{1,3}\s*-?\s*\d{1,4}[а-яёa-zА-ЯЁA-Z]?", t):
        return True
    if re.fullmatch(r"\d{2,4}[а-яёa-zА-ЯЁA-Z]?", t):
        return True
    return False


def is_fio_token(token: str) -> bool:
    t = _clean_text(token)
    if not t:
        return False
    low = t.lower()
    if low in {"поляк", "гребнев", "лек", "начальник учебного процесса"}:
        return True
    if re.search(r"\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.[А-ЯЁ]\.", t):
        return True
    if re.search(r"\b[А-ЯЁ]\.[А-ЯЁ]\.\s*[А-ЯЁ][а-яё]+", t):
        return True
    if re.fullmatch(
        r"(?:доц\.?|проф\.?|преп\.?|ст\.?\s*преп\.?)\s*[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ]\.[А-ЯЁ]\.)?",
        t,
        flags=re.IGNORECASE,
    ):
        return True
    if re.fullmatch(r"[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+", t):
        return True
    return False


def is_non_subject_noise(token: str) -> bool:
    t = _clean_text(token)
    if not t:
        return True
    low = t.lower()
    if is_room_token(t) or is_fio_token(t):
        return True
    if re.fullmatch(r"\d+\s*-\s*\d+\s*часы?", low) or "часы" in low:
        return True
    if re.fullmatch(r"\d+\s*пп", low):
        return True
    return False


def split_lesson_components(lines: list[str]) -> dict:
    subjects: list[str] = []
    rooms: list[str] = []
    fios: list[str] = []
    dates: list[tuple[int, int]] = []

    raw_tokens: list[str] = []
    for line in lines:
        for dt_pair in extract_explicit_dates(line):
            if dt_pair not in dates:
                dates.append(dt_pair)
        line_no_dates = strip_explicit_dates(line)
        for part in re.split(r"\s*[—|·]\s*", line_no_dates):
            p = _clean_text(part.strip(" ,;."))
            if p and p not in raw_tokens:
                raw_tokens.append(p)

    for tok in raw_tokens:
        room_match = re.search(
            r"(?:зал\s+ГУК|Спортивный зал|\b[А-ЯЁA-Z]{1,3}\s*-?\s*\d{2,4}[а-яёa-zА-ЯЁA-Z]?\b)",
            tok,
        )
        if is_room_token(tok):
            if tok not in rooms:
                rooms.append(tok)
        elif is_fio_token(tok):
            if tok not in fios:
                fios.append(tok)
        else:
            rem = tok
            if room_match and len(tok) > 12:
                r_str = _clean_text(room_match.group(0))
                if r_str and r_str not in rooms:
                    rooms.append(r_str)
                rem = _clean_text(
                    (tok[: room_match.start()] + " " + tok[room_match.end() :]).strip(
                        " -—·,;."
                    )
                )
            if rem and not is_non_subject_noise(rem) and rem not in subjects:
                subjects.append(rem)

    return {
        "subjects": subjects,
        "rooms": rooms,
        "fios": fios,
        "dates": dates,
    }


def lesson_matches_date(lines: list[str], target_dt: datetime) -> bool:
    all_dates: list[tuple[int, int]] = []
    for line in lines:
        all_dates.extend(extract_explicit_dates(line))

    if not all_dates:
        return True

    return (target_dt.day, target_dt.month) in all_dates


def load_users() -> dict:
    if os.path.exists(USERS_FILE):
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_users(data: dict) -> None:
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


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


def _read_excel_sheet(filepath: str, sheet_name: str = "Лист1") -> pd.DataFrame:
    try:
        return pd.read_excel(filepath, sheet_name=sheet_name, engine="calamine")
    except Exception:
        return pd.read_excel(filepath, sheet_name=sheet_name)


def _extract_row_text(df: pd.DataFrame, r_idx: int, cols: list[int]) -> str:
    row_items: list[str] = []
    for c in cols:
        if 0 <= c < df.shape[1]:
            cleaned = _clean_text(df.iloc[r_idx, c])
            if cleaned and cleaned not in row_items:
                row_items.append(cleaned)
    return " — ".join(row_items)


def _collect_block_lines_with_span_fallback(
    df: pd.DataFrame,
    p_start: int,
    p_end: int,
    cols: list[int],
    all_group_cols: list[int],
) -> list[str]:
    """
    Собирает строки пары для группы. Если в блоке есть только метаданные/даты или строка
    в таблице растянута на соседние столбцы (объединённая ячейка в Excel), подтягивает
    недостающую часть из прилегающих столбцов этой же строки.
    """
    lines: list[str] = []
    min_c = min(all_group_cols) if all_group_cols else (min(cols) if cols else 6)
    max_c = max(all_group_cols) if all_group_cols else (max(cols) if cols else 29)

    for r in range(p_start, p_end):
        line_txt = _extract_row_text(df, r, cols)
        if not line_txt:
            # Проверяем, не лежит ли объединенный текст по этой строке левее/правее
            for c in range(max(6, min(cols) - 6), min(max_c + 1, max(cols) + 7)):
                cand = _clean_text(df.iloc[r, c])
                if cand and cand not in line_txt:
                    line_txt = f"{line_txt} — {cand}".strip(" —") if line_txt else cand
        if line_txt:
            lines.append(line_txt)

    # Если извлечённые строки содержат только даты/аудиторию/ФИО без предмета,
    # добираем предмет из соседних колонок того же блока пар
    comp = split_lesson_components(lines)
    if not comp["subjects"] and lines:
        for r in range(p_start, p_end):
            for c in range(min_c, min(max_c + 1, df.shape[1])):
                cand = _clean_text(df.iloc[r, c])
                if cand and not is_non_subject_noise(cand) and not extract_explicit_dates(cand):
                    if cand not in " ".join(lines):
                        lines.insert(0, cand)
                        break

    return lines


def _is_shared_block(
    df: pd.DataFrame,
    p_start: int,
    p_end: int,
    group_name: str,
    groups: dict[str, list[int]],
    all_group_cols: list[int],
) -> tuple[bool, list[str]]:
    target_lines = _collect_block_lines_with_span_fallback(
        df, p_start, p_end, groups[group_name], all_group_cols
    )
    if not target_lines:
        return False, []

    target_comp = split_lesson_components(target_lines)
    target_subjs = {s.lower() for s in target_comp["subjects"]}
    target_norm = " ".join(target_lines).lower()
    shared_groups: list[str] = [group_name]

    for other_g, other_cols in groups.items():
        if other_g == group_name:
            continue
        other_lines = _collect_block_lines_with_span_fallback(
            df, p_start, p_end, other_cols, all_group_cols
        )
        if not other_lines:
            continue
        other_comp = split_lesson_components(other_lines)
        other_subjs = {s.lower() for s in other_comp["subjects"]}
        other_norm = " ".join(other_lines).lower()

        same_subject = bool(target_subjs and other_subjs and (target_subjs & other_subjs))
        same_text = target_norm == other_norm or (
            len(target_norm) >= 6
            and (target_norm in other_norm or other_norm in target_norm)
        )
        if same_subject or same_text:
            shared_groups.append(other_g)

    merged_groups = list(dict.fromkeys(shared_groups))
    return len(merged_groups) >= 2, merged_groups


def parse_schedule(filepath: str) -> dict:
    df = _read_excel_sheet(filepath, sheet_name="Лист1")

    groups: dict[str, list[int]] = {}
    for col_idx in range(6, df.shape[1]):
        g_name = _clean_text(df.iloc[9, col_idx])
        if g_name:
            groups[g_name] = list(range(col_idx, min(col_idx + 4, df.shape[1])))

    all_group_cols = [c for cols in groups.values() for c in cols]

    day_starts = []
    for r_idx in range(df.shape[0]):
        val = _clean_text(df.iloc[r_idx, 4])
        if val.upper() in DAYS_RU:
            day_starts.append((r_idx, val.upper()))

    calendar_weeks: dict[tuple[int, int], str] = {}
    schedule_data: dict[str, dict[str, dict[str, list]]] = {
        g: {"неделя 1": {}, "неделя 2": {}} for g in groups
    }
    group_subjects: dict[str, list[str]] = {g: [] for g in groups}

    for idx, (start_r, day_name) in enumerate(day_starts):
        end_r = day_starts[idx + 1][0] if idx + 1 < len(day_starts) else len(df)
        week_key = "неделя 1" if idx < 6 else "неделя 2"

        for r in range(start_r, end_r):
            for month_num, col_i in MONTH_COL_MAP.items():
                if col_i < df.shape[1]:
                    cell_val = _clean_text(df.iloc[r, col_i])
                    if cell_val:
                        try:
                            day_num = int(float(cell_val))
                            if 1 <= day_num <= 31:
                                calendar_weeks[(month_num, day_num)] = week_key
                        except ValueError:
                            pass

        pair_blocks = []
        current_pair = None
        for r in range(start_r, end_r):
            pair_val = _clean_text(df.iloc[r, 5]) if df.shape[1] > 5 else ""
            if pair_val:
                if current_pair is not None:
                    pair_blocks.append((current_pair[0], current_pair[1], r))
                current_pair = (pair_val, r)
        if current_pair is not None:
            pair_blocks.append((current_pair[0], current_pair[1], end_r))

        for g_name, cols in groups.items():
            day_lessons = []
            for pair_label, p_start, p_end in pair_blocks:
                lines = _collect_block_lines_with_span_fallback(
                    df, p_start, p_end, cols, all_group_cols
                )
                if lines:
                    is_shared, shared_groups = _is_shared_block(
                        df, p_start, p_end, g_name, groups, all_group_cols
                    )
                    comp = split_lesson_components(lines)
                    for subj in comp["subjects"]:
                        cleaned_subj = _clean_text(subj.strip(" .;/"))
                        if (
                            cleaned_subj
                            and len(cleaned_subj) >= 2
                            and not is_non_subject_noise(cleaned_subj)
                            and cleaned_subj not in group_subjects[g_name]
                        ):
                            group_subjects[g_name].append(cleaned_subj)

                    day_lessons.append(
                        {
                            "pair": pair_label,
                            "pairs": [pair_label],
                            "lines": lines,
                            "is_shared": is_shared,
                            "shared_groups": shared_groups,
                        }
                    )
            schedule_data[g_name][week_key][day_name] = day_lessons

    subject_index: dict[str, dict[str, str]] = {}
    for g_name, subjs in group_subjects.items():
        subject_index[g_name] = {}
        for s in subjs:
            h = hashlib.md5(f"{g_name}::{s}".encode("utf-8")).hexdigest()[:10]
            subject_index[g_name][h] = s

    return {
        "groups": list(groups.keys()),
        "calendar_weeks": calendar_weeks,
        "data": schedule_data,
        "group_subjects": group_subjects,
        "subject_index": subject_index,
    }


def resolve_week_key(parsed: dict, target_dt: datetime) -> str:
    mapped = parsed["calendar_weeks"].get((target_dt.month, target_dt.day))
    if mapped:
        return mapped
    return "неделя 1" if target_dt.isocalendar()[1] % 2 == 1 else "неделя 2"


def _merge_consecutive_identical_pairs(lessons: list[dict]) -> list[dict]:
    """
    Объединяет ровно два подряд идущих одинаковых занятия (один предмет,
    те же преподаватель/аудитория/даты/поток) в один блок с двумя временами рядом.
    """
    merged: list[dict] = []
    i = 0
    while i < len(lessons):
        cur = lessons[i]
        cur_comp = split_lesson_components(cur["lines"])
        cur_sig = (
            tuple(s.lower() for s in cur_comp["subjects"]),
            tuple(r.lower() for r in cur_comp["rooms"]),
            tuple(f.lower() for f in cur_comp["fios"]),
            tuple(cur_comp["dates"]),
            bool(cur.get("is_shared")),
            tuple(cur.get("shared_groups") or []),
        )

        if i + 1 < len(lessons):
            nxt = lessons[i + 1]
            nxt_comp = split_lesson_components(nxt["lines"])
            nxt_sig = (
                tuple(s.lower() for s in nxt_comp["subjects"]),
                tuple(r.lower() for r in nxt_comp["rooms"]),
                tuple(f.lower() for f in nxt_comp["fios"]),
                tuple(nxt_comp["dates"]),
                bool(nxt.get("is_shared")),
                tuple(nxt.get("shared_groups") or []),
            )
            if cur_sig[0] and cur_sig == nxt_sig:
                combined_lines = list(dict.fromkeys(cur["lines"] + nxt["lines"]))
                merged.append(
                    {
                        "pair": f"{cur['pair']}, {nxt['pair']}",
                        "pairs": [cur["pair"], nxt["pair"]],
                        "lines": combined_lines,
                        "is_shared": cur.get("is_shared", False),
                        "shared_groups": cur.get("shared_groups", []),
                    }
                )
                i += 2
                continue

        merged.append(cur)
        i += 1
    return merged


def get_active_lessons_for_date(
    parsed: dict, group: str, target_dt: datetime
) -> list[dict]:
    day_name = DAYS_RU[target_dt.weekday()]
    week_key = resolve_week_key(parsed, target_dt)
    raw_lessons = parsed["data"].get(group, {}).get(week_key, {}).get(day_name, [])

    active: list[dict] = []
    for item in raw_lessons:
        filtered_lines = [
            line for line in item["lines"] if lesson_matches_date([line], target_dt)
        ]
        if filtered_lines:
            active.append(
                {
                    "pair": item["pair"],
                    "pairs": item.get("pairs") or [item["pair"]],
                    "lines": filtered_lines,
                    "is_shared": item.get("is_shared", False),
                    "shared_groups": item.get("shared_groups", [group]),
                }
            )
    return _merge_consecutive_identical_pairs(active)


def get_week_lessons_for_display(
    parsed: dict, group: str, week_key: str, day_name: str
) -> list[dict]:
    raw_lessons = parsed["data"].get(group, {}).get(week_key, {}).get(day_name, [])
    items = [
        {
            "pair": item["pair"],
            "pairs": item.get("pairs") or [item["pair"]],
            "lines": list(item["lines"]),
            "is_shared": item.get("is_shared", False),
            "shared_groups": item.get("shared_groups", [group]),
        }
        for item in raw_lessons
        if item.get("lines")
    ]
    return _merge_consecutive_identical_pairs(items)


def _format_pairs_header(pairs_list: list[str], is_shared: bool, shared_groups: list[str]) -> str:
    time_parts: list[str] = []
    pair_nums: list[str] = []
    for p_raw in pairs_list:
        key = normalize_pair_key(p_raw)
        t_str = PAIR_TIMES.get(key, "")
        if t_str and t_str not in time_parts:
            time_parts.append(t_str)
        pair_label = f"{key} пара" if key else _clean_text(p_raw)
        if pair_label and pair_label not in pair_nums:
            pair_nums.append(pair_label)

    left = " · ".join(time_parts) if time_parts else ""
    right = ", ".join(pair_nums)
    base = f"{left}  ·  {right}" if (left and right) else (left or right)

    if is_shared and len(shared_groups) >= 2:
        stream_str = f"поток ({', '.join(shared_groups)})"
        return f"{base}  ·  {stream_str}" if base else stream_str
    return base


def format_pair_block(item: dict, show_explicit_dates: bool = True) -> str:
    pairs_list = item.get("pairs") or [item["pair"]]
    lines = item["lines"]
    is_shared = item.get("is_shared", False)
    shared_groups = item.get("shared_groups") or []

    comp = split_lesson_components(lines)
    header_line = _format_pairs_header(pairs_list, is_shared, shared_groups)
    out = [f"› <b>{html.escape(header_line)}</b>"]

    if comp["subjects"]:
        subj_text = " / ".join(html.escape(s) for s in comp["subjects"])
        out.append(f"  <b>{subj_text}</b>")

    meta_parts = []
    if comp["rooms"]:
        meta_parts.append(", ".join(html.escape(r) for r in comp["rooms"]))
    if comp["fios"]:
        meta_parts.append(", ".join(html.escape(f) for f in comp["fios"]))

    if meta_parts:
        out.append("  <i>" + "  ·  ".join(html.escape(p) for p in meta_parts) + "</i>")

    if show_explicit_dates and comp["dates"]:
        dates_str = format_dates_label(comp["dates"])
        out.append(f"  <i>Даты: {html.escape(dates_str)}</i>")

    return "\n".join(out)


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
        pretty_date, f"{label}  ·  {group}  ·  {week_key}"
    )
    if not lessons:
        return f"{header}\n\n◦ <i>пар нет</i>"

    cards = [format_pair_block(item, show_explicit_dates=True) for item in lessons]
    return header + "\n\n" + "\n\n".join(cards)


def format_week_text(parsed: dict, group: str, week_key: str) -> str:
    parts = [f"<b>{html.escape(group)}  ·  {html.escape(week_key)}</b>"]

    for day_name in DAYS_RU[:6]:
        lessons = get_week_lessons_for_display(parsed, group, week_key, day_name)
        parts.append("\n" + format_day_section_header(day_name.capitalize()))
        if not lessons:
            parts.append("◦ <i>пар нет</i>")
        else:
            for item in lessons:
                parts.append(format_pair_block(item, show_explicit_dates=True))

    return "\n".join(parts).strip()


def format_exams_text(group: str) -> str:
    return (
        f"<b>Расписание экзаменов</b>\n"
        f"<i>Группа: {html.escape(group)}</i>\n"
        f"┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄\n\n"
        f"✦ <i>Расписания экзаменов пока нет — как только оно появится, сразу обновим.</i>"
    )


def format_semwork_list_text(parsed: dict, group: str, rec: dict) -> str:
    subjects = parsed.get("group_subjects", {}).get(group, [])
    group_notes = (rec.get("sem_notes") or {}).get(group) or {}

    lines = [
        "<b>Семестровые работы</b>",
        f"<i>Группа: {html.escape(group)}</i>",
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄",
        "<i>Сюда вы можете добавлять свои заметки, даты сдачи и важные пометки по предметам</i>",
        "",
    ]

    if not subjects:
        lines.append("◦ <i>Предметы для этой группы не найдены.</i>")
    else:
        for subj in subjects:
            note_list = group_notes.get(subj) or []
            badge = f"  ·  <i>заметок: {len(note_list)}</i>" if note_list else ""
            lines.append(f"• <b>{html.escape(subj)}</b>{badge}")
            for n_item in note_list:
                lines.append(f"    ◦ {html.escape(str(n_item))}")

    lines.append("\n<i>Нажми на нужный предмет ниже, чтобы добавить или посмотреть заметки:</i>")
    return "\n".join(lines)


def format_semwork_subject_text(group: str, subj: str, notes: list[str]) -> str:
    lines = [
        "<b>Семестровая работа</b>",
        f"<i>{html.escape(group)}  ·  {html.escape(subj)}</i>",
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄",
        "<i>Сюда вы можете добавить свои заметки, даты сдачи и важные пометки</i>",
        "",
    ]
    if notes:
        lines.append("<b>Твои заметки:</b>")
        for idx, n_txt in enumerate(notes, start=1):
            lines.append(f"{idx}. {html.escape(str(n_txt))}")
    else:
        lines.append("◦ <i>Заметок по этому предмету пока нет.</i>")

    lines.append("\n<b>Напиши текст заметки следующим сообщением</b> (например, тему или дату сдачи):")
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


def week_keyboard(current_week: str) -> InlineKeyboardMarkup:
    other_week = "неделя 2" if current_week == "неделя 1" else "неделя 1"
    other_label = "Следующая неделя (2)" if other_week == "неделя 2" else "Предыдущая неделя (1)"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(text=other_label, callback_data=f"view_week:{other_week}")],
            [InlineKeyboardButton(text="Назад в меню", callback_data="back_menu")],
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
    rows: list[list[InlineKeyboardButton]] = []
    for h_key, subj_name in subj_map.items():
        short_label = subj_name if len(subj_name) <= 34 else subj_name[:31] + "..."
        rows.append(
            [
                InlineKeyboardButton(
                    text=short_label, callback_data=f"sem_subj:{h_key}"
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="Назад в меню", callback_data="back_menu")])
    return InlineKeyboardMarkup(rows)


def semwork_subject_keyboard(h_key: str, has_notes: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if has_notes:
        rows.append(
            [
                InlineKeyboardButton(
                    text="Очистить заметки", callback_data=f"sem_clear:{h_key}"
                )
            ]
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
    txt = _clean_text(update.message.text)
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

    if data.startswith("view_week:"):
        chosen_week = data.split(":", 1)[1]
        if chosen_week not in ("неделя 1", "неделя 2"):
            chosen_week = resolve_week_key(parsed, datetime.now(TZ))
        rec["awaiting_sem_note"] = None
        await send_long_message(
            context.bot,
            chat_id,
            format_week_text(parsed, group, chosen_week),
            reply_markup=week_keyboard(chosen_week),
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
        cur_week = resolve_week_key(parsed, now)
        text = format_week_text(parsed, group, cur_week)
        kb = week_keyboard(cur_week)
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
        if is_weekend and not lessons:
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
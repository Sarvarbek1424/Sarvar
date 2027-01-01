from __future__ import annotations

import math
from typing import Optional

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonPollType,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from utils.text_utils import format_time_limit_label


def remove_keyboard() -> ReplyKeyboardRemove:
    return ReplyKeyboardRemove()


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📝 Yangi test yaratish"),
                KeyboardButton(text="📂 Fayl/Rasm orqali test"),
            ],
            [
                KeyboardButton(text="📋 Mening testlarim"),
                KeyboardButton(text="ℹ️ Yordam"),
            ],
        ],
        resize_keyboard=True,
        input_field_placeholder="Fayl/rasm yuboring yoki menyudan tanlang…",
    )


def question_creation_kb() -> ReplyKeyboardMarkup:
    """Reply keyboard matching @QuizBot screenshot with native 'Savol tuzish' poll button."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="Savol tuzish",
                    request_poll=KeyboardButtonPollType(type="quiz"),
                )
            ],
            [
                KeyboardButton(text="✍️ Qo'lda yozish"),
                KeyboardButton(text="📄 Matn/Fayldan qo'shish"),
            ],
            [
                KeyboardButton(text="✅ Yakunlash"),
                KeyboardButton(text="❌ Bekor qilish"),
            ],
        ],
        resize_keyboard=True,
        input_field_placeholder="Savol tuzing, media/matn yuboring yoki fayl tashlang…",
    )


def cancel_only_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Bekor qilish")]],
        resize_keyboard=True,
    )


def skip_or_cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="/skip")],
            [KeyboardButton(text="❌ Bekor qilish")],
        ],
        resize_keyboard=True,
    )


def question_count_kb(total: int, prefix: str = "cnt") -> InlineKeyboardMarkup:
    """Build preset chunk-size picker: splits all questions into non-overlapping parts.

    Example: 400 questions with '25 tadan' produces 16 parts (1-25, 26-50, ..., 376-400).
    """
    presets = [15, 25, 30, 50]
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for p in presets:
        if p < total:
            parts = math.ceil(total / p)
            row.append(
                InlineKeyboardButton(
                    text=f"{p} tadan ({parts} qism)",
                    callback_data=f"{prefix}:{p}",
                )
            )
            if len(row) == 2:
                rows.append(row)
                row = []
    if row:
        rows.append(row)

    rows.append(
        [
            InlineKeyboardButton(
                text=f"Barchasi bitta testda ({total} ta)",
                callback_data=f"{prefix}:0",
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="✏️ O'zim kiritaman", callback_data=f"{prefix}:custom"),
            InlineKeyboardButton(text="❌ Bekor qilish", callback_data=f"{prefix}:cancel"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def time_limit_kb(prefix: str = "time", current: Optional[int] = None) -> InlineKeyboardMarkup:
    presets = [10, 15, 30, 45, 60, 120, 300]
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for sec in presets:
        label = format_time_limit_label(sec)
        if current == sec:
            label = f"✅ {label}"
        row.append(InlineKeyboardButton(text=label, callback_data=f"{prefix}:{sec}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def quiz_actions_kb(
    quiz_id: int,
    share_code: str,
    bot_username: str,
    question_count: int,
    include_edit: bool = True,
    chunk_size: int = 0,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if question_count > 0:
        if chunk_size > 0 and question_count > chunk_size:
            total_parts = math.ceil(question_count / chunk_size)
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"📚 Qismlarni tanlash ({total_parts} ta • {chunk_size} tadan)",
                        callback_data=f"parts:{quiz_id}:0",
                    ),
                ]
            )
            rows.append(
                [
                    InlineKeyboardButton(text="▶️ Barchasini boshlash", callback_data=f"run:{quiz_id}"),
                    InlineKeyboardButton(text="🏆 Reyting", callback_data=f"lb:{quiz_id}"),
                ]
            )
        else:
            rows.append(
                [
                    InlineKeyboardButton(text="▶️ Boshlash", callback_data=f"run:{quiz_id}"),
                    InlineKeyboardButton(
                        text="👥 Guruhda o'ynash",
                        url=f"https://t.me/{bot_username}?startgroup=play_{share_code}",
                    ),
                ]
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        text="📤 Ulashish",
                        switch_inline_query=share_code,
                    ),
                    InlineKeyboardButton(text="🏆 Reyting", callback_data=f"lb:{quiz_id}"),
                ]
            )

    if include_edit:
        rows.append(
            [
                InlineKeyboardButton(text="⚙️ Sozlamalar", callback_data=f"cfg:{quiz_id}"),
                InlineKeyboardButton(text="➕ Savol qo'shish", callback_data=f"addq:{quiz_id}"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"del_ask:{quiz_id}"),
                InlineKeyboardButton(text="⬅️ Ro'yxat", callback_data="myq:list"),
            ]
        )

    return InlineKeyboardMarkup(inline_keyboard=rows)


def quiz_parts_kb(
    quiz_id: int,
    total_questions: int,
    chunk_size: int,
    page: int = 0,
    per_page: int = 16,
) -> InlineKeyboardMarkup:
    """Grid of non-overlapping quiz parts (e.g., 1-qism (1-25), 2-qism (26-50), ...)."""
    total_parts = math.ceil(total_questions / chunk_size) if chunk_size > 0 else 1
    total_pages = max(1, math.ceil(total_parts / per_page))
    page = max(0, min(page, total_pages - 1))

    start_part = page * per_page + 1
    end_part = min(total_parts, start_part + per_page - 1)

    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for p in range(start_part, end_part + 1):
        s_idx = (p - 1) * chunk_size + 1
        e_idx = min(total_questions, p * chunk_size)
        row.append(
            InlineKeyboardButton(
                text=f"🧩 {p}-qism ({s_idx}–{e_idx})",
                callback_data=f"partview:{quiz_id}:{p}",
            )
        )
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"parts:{quiz_id}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"parts:{quiz_id}:{page + 1}"))
        rows.append(nav)

    rows.append(
        [
            InlineKeyboardButton(text="🏆 Umumiy reyting", callback_data=f"lb:{quiz_id}"),
            InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"view:{quiz_id}"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def part_actions_kb(
    quiz_id: int,
    share_code: str,
    bot_username: str,
    part_num: int,
    page: int = 0,
) -> InlineKeyboardMarkup:
    """Actions for a single non-overlapping quiz part."""
    part_code = f"{share_code}_p{part_num}"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"▶️ {part_num}-qismni boshlash",
                    callback_data=f"runpart:{quiz_id}:{part_num}",
                ),
                InlineKeyboardButton(
                    text="👥 Guruhda o'ynash",
                    url=f"https://t.me/{bot_username}?startgroup=play_{part_code}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📤 Ulashish",
                    switch_inline_query=part_code,
                ),
                InlineKeyboardButton(
                    text=f"🏆 {part_num}-qism reytingi",
                    callback_data=f"partlb:{quiz_id}:{part_num}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Barcha qismlar",
                    callback_data=f"parts:{quiz_id}:{page}",
                ),
            ],
        ]
    )


def quiz_settings_kb(quiz: dict) -> InlineKeyboardMarkup:
    """Toggle panel mirroring the settings in the uploaded @QuizBot / Telegram Poll screenshots."""
    qid = quiz["id"]

    def icon(val: int | bool) -> str:
        return "🟢" if val else "⚪"

    show_voters = not bool(quiz["is_anonymous"])
    mode_label = "Poll (Viktorina)" if quiz["mode"] == "poll" else "Inline tugmalar"
    total_q = int(quiz.get("question_count", 0))
    chunk = int(quiz.get("chunk_size") or 0)
    if chunk > 0 and total_q > chunk:
        parts = math.ceil(total_q / chunk)
        q_lim_label = f"{chunk} tadan ({parts} qism)"
    else:
        q_lim_label = f"Barchasi ({total_q})"

    rows = [
        [
            InlineKeyboardButton(
                text=f"{icon(show_voters)} Kimlar ovoz berganini ko'rsatish",
                callback_data=f"tog:{qid}:is_anonymous",
            )
        ],
        [
            InlineKeyboardButton(
                text=f"{icon(quiz['shuffle_questions'])} Savollarni aralashtirish",
                callback_data=f"tog:{qid}:shuffle_questions",
            )
        ],
        [
            InlineKeyboardButton(
                text=f"{icon(quiz['shuffle_options'])} Variantlarni aralashtirish",
                callback_data=f"tog:{qid}:shuffle_options",
            )
        ],
        [
            InlineKeyboardButton(
                text=f"{icon(quiz['allow_multiple_answers'])} Bir nechta javobga ruxsat",
                callback_data=f"tog:{qid}:allow_multiple_answers",
            )
        ],
        [
            InlineKeyboardButton(
                text=f"{icon(quiz['allow_revote'])} Qayta ovoz berishga ruxsat",
                callback_data=f"tog:{qid}:allow_revote",
            )
        ],
        [
            InlineKeyboardButton(
                text=f"⏱ Vaqt: {format_time_limit_label(quiz['time_limit'])}",
                callback_data=f"cfg_time:{qid}",
            ),
            InlineKeyboardButton(
                text=f"📦 Bo'lak: {q_lim_label}",
                callback_data=f"cfg_cnt:{qid}",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"🎮 Rejim: {mode_label}",
                callback_data=f"tog:{qid}:mode",
            )
        ],
        [
            InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"view:{qid}"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def my_quizzes_list_kb(quizzes: list[dict]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for q in quizzes:
        title = q["title"][:32] + ("…" if len(q["title"]) > 32 else "")
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"📝 {title} ({q['question_count']} savol)",
                    callback_data=f"view:{q['id']}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_delete_kb(quiz_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Ha, o'chirilsin", callback_data=f"del_yes:{quiz_id}"),
                InlineKeyboardButton(text="❌ Yo'q", callback_data=f"view:{quiz_id}"),
            ]
        ]
    )


def inline_question_kb(
    run_id: int,
    q_idx: int,
    options: list[str],
    selected: Optional[set[int]] = None,
    allow_multiple: bool = False,
) -> InlineKeyboardMarkup:
    """Inline keyboard for Inline quiz mode (compact letter buttons, full text is in message)."""
    letters = "ABCDEFGHIJKL"
    selected = selected or set()
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for idx, _opt in enumerate(options):
        letter = letters[idx] if idx < len(letters) else str(idx + 1)
        mark = "✅ " if idx in selected else ""
        row.append(
            InlineKeyboardButton(
                text=f"{mark}{letter}",
                callback_data=f"ians:{run_id}:{q_idx}:{idx}",
            )
        )
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if allow_multiple:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📨 Javobni tasdiqlash",
                    callback_data=f"isub:{run_id}:{q_idx}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def run_control_kb(run_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⏹ Testni to'xtatish", callback_data=f"stoprun:{run_id}"),
            ]
        ]
    )

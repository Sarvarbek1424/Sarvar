from __future__ import annotations

import html
import math

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    Message,
)

from database import Database
from keyboards import main_menu_kb, part_actions_kb, quiz_actions_kb
from utils.text_utils import format_time_limit_label

router = Router(name="common")


def format_quiz_card(quiz: dict, bot_username: str, stats: dict | None = None) -> str:
    title = html.escape(quiz["title"])
    desc = html.escape(quiz.get("description") or "")
    total_q = int(quiz.get("question_count", 0))
    chunk = int(quiz.get("chunk_size") or 0)
    t_lim = format_time_limit_label(int(quiz.get("time_limit", 30)))
    share_link = f"https://t.me/{bot_username}?start=quiz_{quiz['share_code']}"

    lines = [f"📝 <b>{title}</b>"]
    if desc:
        lines.append(f"<i>{desc}</i>")
    lines.append("")
    if chunk > 0 and total_q > chunk:
        parts = math.ceil(total_q / chunk)
        lines.append(f"❓ Jami savollar: <b>{total_q}</b> ta")
        lines.append(f"📦 Bo'lingan: <b>{chunk} tadan</b> ({parts} ta mustaqil qism — savollar takrorlanmaydi!)")
    else:
        lines.append(f"❓ Savollar: <b>{total_q}</b> ta")
    lines.append(f"⏱ Har bir savolga vaqt: <b>{t_lim}</b>")
    lines.append(
        f"🔀 Har qism ichida aralashtirish: savollar {'✅' if quiz['shuffle_questions'] else '❌'} | "
        f"variantlar {'✅' if quiz['shuffle_options'] else '❌'}"
    )
    mode_txt = "Telegram Viktorina (Poll)" if quiz["mode"] == "poll" else "Inline tugmalar"
    lines.append(f"🎮 Rejim: <b>{mode_txt}</b>")
    if stats:
        lines.append(
            f"👥 O'ynaganlar: <b>{stats.get('unique_players', 0)}</b> | "
            f"Urinishlar: <b>{stats.get('total_attempts', 0)}</b>"
        )
    lines.append(f"🔗 Havola: <code>{share_link}</code>")
    return "\n".join(lines)


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    db: Database,
    bot: Bot,
) -> None:
    await state.clear()
    if message.from_user:
        await db.upsert_user(
            message.from_user.id,
            message.from_user.full_name,
            message.from_user.username,
        )

    args = (command.args or "").strip()
    me = await bot.get_me()
    bot_username = me.username or ""

    # Deep link: open quiz card/part or auto-start in group (supports quiz_CODE, quiz_CODE_p3, play_CODE_p3)
    if args.startswith(("quiz_", "play_")):
        is_play = args.startswith("play_")
        payload = args.split("_", 1)[1].strip()
        part_num = 0
        if "_p" in payload:
            code_part, p_str = payload.rsplit("_p", 1)
            if p_str.isdigit():
                share_code = code_part
                part_num = int(p_str)
            else:
                share_code = payload
        else:
            share_code = payload

        quiz = await db.get_quiz_by_code(share_code)
        if not quiz:
            await message.answer(
                "❌ Bunday test topilmadi yoki o'chirilgan.",
                reply_markup=main_menu_kb() if message.chat.type == "private" else None,
            )
            return

        if is_play and message.chat.type in ("group", "supergroup"):
            from handlers.quiz_runner import start_quiz_run

            await start_quiz_run(
                bot=bot,
                db=db,
                chat_id=message.chat.id,
                started_by=message.from_user.id if message.from_user else 0,
                quiz=quiz,
                is_group=True,
                part_num=part_num,
            )
            return

        chunk = int(quiz.get("chunk_size") or 0)
        total_q = int(quiz.get("question_count", 0))
        if part_num >= 1 and chunk > 0:
            total_parts = math.ceil(total_q / chunk)
            if part_num <= total_parts:
                s_idx = (part_num - 1) * chunk + 1
                e_idx = min(total_q, part_num * chunk)
                text = (
                    f"🧩 <b>«{html.escape(quiz['title'])}» — {part_num}-qism</b>\n\n"
                    f"❓ Savollar: <b>{s_idx}–{e_idx}</b> ({e_idx - s_idx + 1} ta)\n"
                    f"⏱ Har bir savolga: <b>{format_time_limit_label(int(quiz['time_limit']))}</b>\n"
                    f"🔀 Savollar va variantlar aralashtiriladi (boshqa qismlardagi savollar tushmaydi!)."
                )
                await message.answer(
                    text,
                    reply_markup=part_actions_kb(quiz["id"], quiz["share_code"], bot_username, part_num),
                    parse_mode="HTML",
                )
                return

        stats = await db.get_quiz_stats(quiz["id"])
        is_owner = bool(message.from_user and message.from_user.id == quiz["creator_id"])
        await message.answer(
            format_quiz_card(quiz, bot_username, stats),
            reply_markup=quiz_actions_kb(
                quiz["id"],
                quiz["share_code"],
                bot_username,
                quiz["question_count"],
                include_edit=is_owner,
                chunk_size=chunk,
            ),
            parse_mode="HTML",
        )
        return

    welcome = (
        "👋 <b>Assalomu alaykum!</b>\n\n"
        "Men — <b>QuizBot Pro</b>. Oddiy @QuizBot dagi barcha imkoniyatlar va undan ham ko'prog'i:\n\n"
        "📂 <b>Fayl yoki rasm yuboring</b> — barcha formatlarni (.txt, .docx, .doc, .pdf, .xlsx, .xls, "
        ".csv, .json, .pptx, .odt, .rtf va barcha rasm formatlari) o'qib, avtomatik test tuzaman!\n"
        "🧹 Bir xil savol va javobli takrorlardan <b>bittasini</b> olaman.\n"
        "🔀 <b>Savollar va javob variantlarini aralashtirib</b> beraman (A → D/B/C).\n"
        "✍️ <b>@QuizBot uslubida</b> qo'lda yoki <i>«Savol tuzish»</i> tugmasi orqali test yarating.\n"
        "⏱ Har bir savolga <b>vaqt chegarasi</b> va yakunda <b>g'oliblar reytingi</b>!\n\n"
        "📌 Cheklovlar: maksimal fayl hajmi <b>10 MB</b>, maksimal savollar soni <b>800 ta</b>.\n"
        "⚠️ Fayl/rasmda savollar bilan birga <b>to'g'ri javoblar</b> bo'lishi shart."
    )
    await message.answer(
        welcome,
        reply_markup=main_menu_kb() if message.chat.type == "private" else None,
        parse_mode="HTML",
    )


@router.message(Command("help"))
@router.message(F.text == "ℹ️ Yordam")
async def cmd_help(message: Message) -> None:
    text = (
        "ℹ️ <b>Qo'llanma va qo'llab-quvvatlanadigan formatlar</b>\n\n"
        "<b>1. Qo'lda test yaratish (@QuizBot uslubida):</b>\n"
        "• «📝 Yangi test yaratish» tugmasini bosing.\n"
        "• Sarlavha va tavsif kiriting (ixtiyoriy: /skip).\n"
        "• Savoldan oldin ko'rsatiladigan <b>matn/rasm/video</b> yuborishingiz mumkin.\n"
        "• <b>«Savol tuzish»</b> tugmasi orqali Telegram'ning o'z viktorina oynasini oching.\n"
        "• Yoki <b>«✍️ Qo'lda yozish»</b> tugmasi bilan oddiy matnda kiriting.\n\n"
        "<b>2. Fayl yoki rasmdan test yaratish:</b>\n"
        "Menga istalgan payt fayl yoki rasm yuboring! Qo'llab-quvvatlanadigan formatlar:\n"
        "• Hujjatlar: <code>.txt, .docx, .doc, .pdf, .xlsx, .xls, .csv, .tsv, .json, .pptx, .odt, .rtf, .html, .xml</code>\n"
        "• Rasmlar: <code>.jpg, .jpeg, .png, .webp, .heic, .bmp, .tiff, .gif</code> va Telegram rasmlari\n\n"
        "<b>3. Fayl ichidagi namuna ko'rinishlar:</b>\n"
        "<pre>1. O'zbekiston poytaxti qaysi?\n"
        "A) Samarqand\n"
        "+B) Toshkent\n"
        "C) Buxoro\n"
        "D) Xiva</pre>\n"
        "yoki oxirida <code>Javob: B</code> / <code>Answer: B</code> / <code>Javoblar: 1-B, 2-A, ...</code>\n"
        "yoki Moodle formati (<code>++++</code> / <code>====</code> / <code>#</code>).\n\n"
        "<b>4. Asosiy buyruqlar:</b>\n"
        "/start — Bosh menyu\n"
        "/newquiz — Yangi test yaratish\n"
        "/quizzes — Mening testlarim\n"
        "/done — Test yaratishni yakunlash\n"
        "/skip — Ixtiyoriy bosqichni o'tkazib yuborish\n"
        "/stop — Faol testni to'xtatib, reytingni ko'rish\n"
        "/cancel — Joriy amalni bekor qilish"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb() if message.chat.type == "private" else None)


@router.message(Command("cancel"))
@router.message(F.text == "❌ Bekor qilish")
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    current = await state.get_state()
    await state.clear()
    msg = "✅ Joriy amal bekor qilindi." if current else "Hozir faol amal yo'q."
    await message.answer(
        msg,
        reply_markup=main_menu_kb() if message.chat.type == "private" else None,
    )


@router.inline_query()
async def inline_share_quiz(inline_query: InlineQuery, db: Database, bot: Bot) -> None:
    query = (inline_query.query or "").strip()
    me = await bot.get_me()
    bot_username = me.username or ""

    quizzes: list[dict] = []
    if query:
        by_code = await db.get_quiz_by_code(query)
        if by_code:
            quizzes.append(by_code)

    if not quizzes and inline_query.from_user:
        user_quizzes = await db.list_user_quizzes(inline_query.from_user.id, limit=20)
        if query:
            q_low = query.lower()
            quizzes = [q for q in user_quizzes if q_low in q["title"].lower()]
        else:
            quizzes = user_quizzes

    results: list[InlineQueryResultArticle] = []
    for q in quizzes[:15]:
        if q["question_count"] <= 0:
            continue
        card = format_quiz_card(q, bot_username)
        results.append(
            InlineQueryResultArticle(
                id=str(q["id"]),
                title=f"📝 {q['title']}",
                description=f"{q['question_count']} savol • {format_time_limit_label(q['time_limit'])}",
                input_message_content=InputTextMessageContent(
                    message_text=card,
                    parse_mode="HTML",
                ),
                reply_markup=quiz_actions_kb(
                    q["id"],
                    q["share_code"],
                    bot_username,
                    q["question_count"],
                    include_edit=False,
                    chunk_size=int(q.get("chunk_size") or 0),
                ),
            )
        )

    await inline_query.answer(results, cache_time=5, is_personal=True)
